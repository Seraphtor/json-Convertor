# JSON 字幕轉換工具

將 CapCut／剪映類型嘅 `draft_content.json` 字幕軌轉成 SRT 格式內容，輸出副檔名可以係 `.srt`、`.txt`，或者兩者同時輸出。

## 功能

- 單一 JSON 或資料夾批量轉換
- 將單一 JSON 或資料夾直接拖放到視窗
- 批量遞迴搜尋子資料夾
- 自訂單檔輸出名稱或批量檔名前綴
- 從主影片材料自動取得預設名稱
- 自訂輸出位置並保留批量相對目錄
- UTF-8 日文、中文及 Unicode 字幕
- 同名檔一次確認、背景轉換、進度顯示及取消功能

## 直接執行

需要 Python 3.9 或以上版本，Tkinter 已包含喺標準 Windows Python 安裝入面。首次執行原始碼前安裝拖放依賴：

```powershell
python -m pip install -r requirements.txt
```

```powershell
python app.py
```

## 執行測試

```powershell
python -m unittest discover -s tests -v
```

## 建置免安裝 EXE

```powershell
python -m pip install -r requirements-dev.txt
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

如果要指定另一個完整 Python 環境，可以使用：

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1 -PythonExecutable "C:\path\to\python.exe"
```

建置腳本會鎖定該 Python 所屬嘅 Tcl/Tk 資源，避免 Conda 主環境與子環境版本混用。

完成後嘅檔案位於 `dist\JSON-Subtitle-Converter.exe`。

## 輸出時間規則

JSON 時間以微秒儲存。程式使用整數除法轉成毫秒，避免浮點誤差。例如 `5,800,000` 微秒會輸出為 `00:00:05,800`。
