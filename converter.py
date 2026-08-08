from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Literal, Optional, Sequence, Tuple


OutputFormat = Literal["srt", "txt"]
ConversionStatus = Literal["success", "skipped", "failed"]


class ConversionError(Exception):
    """Base error for project parsing and conversion failures."""


class InvalidProjectError(ConversionError):
    """The JSON is valid, but it is not a supported subtitle project."""


class NoSubtitlesError(InvalidProjectError):
    """The project contains no supported subtitle segments."""


class MissingMaterialError(ConversionError):
    """A timeline segment references a material that does not exist."""


class InvalidOutputNameError(ConversionError):
    """The requested output name is not valid on Windows."""


@dataclass(frozen=True)
class SubtitleCue:
    index: int
    start_us: int
    end_us: int
    text: str


@dataclass(frozen=True)
class ConversionOptions:
    formats: Tuple[OutputFormat, ...] = ("srt",)
    output_directory: Optional[Path] = None
    custom_name: Optional[str] = None
    batch_prefix: Optional[str] = None
    overwrite: bool = False
    batch_mode: bool = False


@dataclass(frozen=True)
class ConversionResult:
    input_path: Path
    outputs: Tuple[Path, ...]
    status: ConversionStatus
    message: str


@dataclass(frozen=True)
class PreparedConversion:
    input_path: Path
    output_paths: Tuple[Path, ...]
    cues: Tuple[SubtitleCue, ...]


_FORBIDDEN_NAME_CHARS = re.compile(r'[\\/:*?"<>|]|[\x00-\x1f]')
_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}
_KNOWN_OUTPUT_SUFFIXES = (".srt", ".txt")


def load_json(input_path: Path) -> Dict[str, Any]:
    """Load a project JSON using UTF-8 with optional BOM support."""

    path = Path(input_path)
    with path.open("r", encoding="utf-8-sig") as source:
        data = json.load(source)
    if not isinstance(data, dict):
        raise InvalidProjectError("JSON 最外層必須係物件。")
    return data


def _material_text(material: Dict[str, Any]) -> str:
    recognized = material.get("recognize_text")
    if isinstance(recognized, str):
        return recognized

    for field_name in ("content", "base_content"):
        nested = material.get(field_name)
        if isinstance(nested, str):
            try:
                nested = json.loads(nested)
            except json.JSONDecodeError:
                continue
        if isinstance(nested, dict) and isinstance(nested.get("text"), str):
            return nested["text"]

    material_id = material.get("id", "未知")
    raise ConversionError(f"字幕材料 {material_id} 缺少可用文字。")


def _timeline_integer(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConversionError(f"字幕時間欄位 {field_name} 必須係整數。")
    if value < 0:
        raise ConversionError(f"字幕時間欄位 {field_name} 不可以係負數。")
    return value


def extract_subtitles(json_data: Dict[str, Any]) -> List[SubtitleCue]:
    """Extract supported subtitle materials in timeline order."""

    tracks = json_data.get("tracks")
    materials = json_data.get("materials")
    if not isinstance(tracks, list) or not isinstance(materials, dict):
        raise InvalidProjectError("JSON 缺少 tracks 或 materials 結構。")

    text_materials = materials.get("texts")
    if not isinstance(text_materials, list):
        raise InvalidProjectError("JSON 缺少 materials.texts 字幕資料。")

    material_by_id: Dict[str, Dict[str, Any]] = {}
    for material in text_materials:
        if isinstance(material, dict) and isinstance(material.get("id"), str):
            material_by_id[material["id"]] = material

    unsorted_cues: List[Tuple[int, int, str, int]] = []
    source_order = 0
    for track in tracks:
        if not isinstance(track, dict) or track.get("type") != "text":
            continue
        segments = track.get("segments")
        if not isinstance(segments, list):
            raise InvalidProjectError("文字軌道缺少 segments 資料。")

        for segment in segments:
            source_order += 1
            if not isinstance(segment, dict):
                raise InvalidProjectError("文字軌道包含無效片段。")
            material_id = segment.get("material_id")
            if not isinstance(material_id, str) or material_id not in material_by_id:
                raise MissingMaterialError(
                    f"字幕片段引用咗不存在嘅材料：{material_id or '未知'}。"
                )

            material = material_by_id[material_id]
            if material.get("type") != "subtitle":
                continue

            timerange = segment.get("target_timerange")
            if not isinstance(timerange, dict):
                raise ConversionError(f"字幕材料 {material_id} 缺少時間資料。")
            start_us = _timeline_integer(timerange.get("start"), "start")
            duration_us = _timeline_integer(timerange.get("duration"), "duration")
            text = _material_text(material)
            unsorted_cues.append(
                (start_us, start_us + duration_us, text, source_order)
            )

    if not unsorted_cues:
        raise NoSubtitlesError("JSON 入面搵唔到可轉換嘅字幕。")

    unsorted_cues.sort(key=lambda item: (item[0], item[3]))
    return [
        SubtitleCue(index, start_us, end_us, text)
        for index, (start_us, end_us, text, _) in enumerate(unsorted_cues, 1)
    ]


def _basename_from_path(value: str) -> str:
    return value.replace("\\", "/").rsplit("/", 1)[-1]


def _video_candidate(material: Dict[str, Any]) -> Optional[str]:
    material_name = material.get("material_name")
    if isinstance(material_name, str) and material_name.strip():
        return Path(_basename_from_path(material_name.strip())).stem
    video_path = material.get("path")
    if isinstance(video_path, str) and video_path.strip():
        return Path(_basename_from_path(video_path.strip())).stem
    return None


def _valid_default_or_fallback(candidate: str, input_path: Path) -> str:
    for value in (candidate, Path(input_path).stem, "subtitle"):
        try:
            return validate_output_name(value)
        except InvalidOutputNameError:
            continue
    return "subtitle"


def derive_default_name(json_data: Dict[str, Any], input_path: Path) -> str:
    """Derive a name from the first video on the main video track."""

    materials = json_data.get("materials")
    tracks = json_data.get("tracks")
    videos = materials.get("videos") if isinstance(materials, dict) else None
    video_list = videos if isinstance(videos, list) else []
    video_by_id = {
        video["id"]: video
        for video in video_list
        if isinstance(video, dict) and isinstance(video.get("id"), str)
    }

    if isinstance(tracks, list):
        for track in tracks:
            if not isinstance(track, dict) or track.get("type") != "video":
                continue
            segments = track.get("segments")
            if not isinstance(segments, list):
                continue
            for segment in segments:
                if not isinstance(segment, dict):
                    continue
                video = video_by_id.get(segment.get("material_id"))
                if video:
                    candidate = _video_candidate(video)
                    if candidate:
                        return _valid_default_or_fallback(candidate, input_path)

    for video in video_list:
        if isinstance(video, dict):
            candidate = _video_candidate(video)
            if candidate:
                return _valid_default_or_fallback(candidate, input_path)

    return _valid_default_or_fallback(Path(input_path).stem, input_path)


def _remove_known_suffix(name: str) -> str:
    lowered = name.casefold()
    for suffix in _KNOWN_OUTPUT_SUFFIXES:
        if lowered.endswith(suffix):
            return name[: -len(suffix)]
    return name


def validate_output_name(name: str) -> str:
    """Validate and normalize a user-facing Windows output base name."""

    normalized = _remove_known_suffix(str(name).strip())
    if not normalized or not normalized.strip("."):
        raise InvalidOutputNameError("輸出名稱唔可以留空或者只包含句點。")
    if _FORBIDDEN_NAME_CHARS.search(normalized):
        raise InvalidOutputNameError(
            '輸出名稱唔可以包含 \\ / : * ? " < > | 或控制字元。'
        )
    if normalized.endswith((" ", ".")):
        raise InvalidOutputNameError("輸出名稱唔可以用空格或句點結尾。")
    reserved_part = normalized.split(".", 1)[0].upper()
    if reserved_part in _RESERVED_NAMES:
        raise InvalidOutputNameError(f"{normalized} 係 Windows 保留名稱。")
    return normalized


def build_output_name(
    default_name: str, custom_name: Optional[str], batch_mode: bool
) -> str:
    """Build the output base name for single-file or batch conversion."""

    safe_default = validate_output_name(default_name)
    if custom_name is None or not custom_name.strip():
        return safe_default

    normalized_custom = validate_output_name(custom_name)
    if batch_mode:
        return validate_output_name(f"{normalized_custom}_{safe_default}")
    return normalized_custom


def format_timestamp(microseconds: int) -> str:
    milliseconds = microseconds // 1_000
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    seconds, milliseconds = divmod(milliseconds, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"


def render_subtitles(cues: Sequence[SubtitleCue]) -> str:
    blocks = [
        "\r\n".join(
            (
                str(cue.index),
                f"{format_timestamp(cue.start_us)} --> {format_timestamp(cue.end_us)}",
                cue.text,
            )
        )
        for cue in cues
    ]
    return "\r\n\r\n".join(blocks) + "\r\n"


def _normalize_formats(formats: Iterable[str]) -> Tuple[OutputFormat, ...]:
    normalized: List[OutputFormat] = []
    for value in formats:
        lowered = str(value).casefold()
        if lowered not in ("srt", "txt"):
            raise ConversionError(f"不支援輸出格式：{value}")
        typed_value: OutputFormat = lowered  # type: ignore[assignment]
        if typed_value not in normalized:
            normalized.append(typed_value)
    if not normalized:
        raise ConversionError("最少要選擇一種輸出格式。")
    return tuple(normalized)


def prepare_conversion(
    input_path: Path, options: ConversionOptions
) -> PreparedConversion:
    """Parse and validate one JSON, without writing any output files."""

    source_path = Path(input_path)
    data = load_json(source_path)
    cues = tuple(extract_subtitles(data))
    default_name = derive_default_name(data, source_path)
    requested_name = options.batch_prefix if options.batch_mode else options.custom_name
    output_name = build_output_name(
        default_name, requested_name, options.batch_mode
    )
    output_directory = (
        Path(options.output_directory)
        if options.output_directory is not None
        else source_path.parent
    )
    formats = _normalize_formats(options.formats)
    output_paths = tuple(output_directory / f"{output_name}.{fmt}" for fmt in formats)
    return PreparedConversion(source_path, output_paths, cues)


def write_prepared_conversion(
    prepared: PreparedConversion, overwrite: bool = False
) -> ConversionResult:
    """Atomically write a previously prepared conversion."""

    collisions = tuple(path for path in prepared.output_paths if path.exists())
    if collisions and not overwrite:
        names = ", ".join(path.name for path in collisions)
        return ConversionResult(
            prepared.input_path,
            (),
            "skipped",
            f"輸出檔已存在，已跳過：{names}",
        )

    content = render_subtitles(prepared.cues)
    temporary_paths: List[Tuple[Path, Path]] = []
    try:
        for output_path in prepared.output_paths:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{output_path.name}.",
                suffix=".tmp",
                dir=str(output_path.parent),
            )
            os.close(descriptor)
            temporary_path = Path(temporary_name)
            with temporary_path.open("w", encoding="utf-8", newline="") as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            temporary_paths.append((temporary_path, output_path))

        for temporary_path, output_path in temporary_paths:
            os.replace(str(temporary_path), str(output_path))

        return ConversionResult(
            prepared.input_path,
            prepared.output_paths,
            "success",
            f"成功輸出 {len(prepared.output_paths)} 個檔案。",
        )
    except OSError as error:
        return ConversionResult(
            prepared.input_path,
            (),
            "failed",
            f"寫入輸出檔失敗：{error}",
        )
    finally:
        for temporary_path, _ in temporary_paths:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def result_from_exception(input_path: Path, error: BaseException) -> ConversionResult:
    if isinstance(error, json.JSONDecodeError):
        message = f"JSON 格式錯誤（第 {error.lineno} 行，第 {error.colno} 欄）。"
        status: ConversionStatus = "failed"
    elif isinstance(error, (InvalidProjectError, NoSubtitlesError)):
        message = str(error)
        status = "skipped"
    elif isinstance(error, ConversionError):
        message = str(error)
        status = "failed"
    elif isinstance(error, OSError):
        message = f"讀取檔案失敗：{error}"
        status = "failed"
    else:
        message = f"未能轉換：{error}"
        status = "failed"
    return ConversionResult(Path(input_path), (), status, message)


def convert_file(input_path: Path, options: ConversionOptions) -> ConversionResult:
    """Prepare and write one JSON conversion, returning a structured result."""

    try:
        prepared = prepare_conversion(input_path, options)
        return write_prepared_conversion(prepared, overwrite=options.overwrite)
    except (ConversionError, json.JSONDecodeError, OSError) as error:
        return result_from_exception(Path(input_path), error)
