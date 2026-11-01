# installer/redist

ضع هنا ملف WebView2 **Evergreen Standalone Installer (x64)** باسم:

`MicrosoftEdgeWebView2RuntimeInstallerX64.exe`

المصدر: https://developer.microsoft.com/microsoft-edge/webview2/ (قسم Evergreen Standalone Installer).
لا يُرفع إلى git (حجمه كبير ونمط `*.exe` في `.gitignore`). `build.py` يرفض البناء على Windows بدونه.
