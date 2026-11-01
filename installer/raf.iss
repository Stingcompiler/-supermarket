; مثبّت رفّ لـWindows 10/11 x64 — Inno Setup 6.3 أو أحدث (x64compatible).
; الملف UTF-8 مع BOM (إلزامي كي تُقرأ النصوص العربية في [Code] و[Run] صحيحة).
; يُبنى عبر: uv run python build.py  (يمرر /DAppVersion من ملف VERSION).
; المصدر: dist\Raf\ من PyInstaller. WebView2 offline في installer\redist\.
; مجلد البيانات %PROGRAMDATA%\RafStore منفصل عن التثبيت ولا يُحذف إلا بخيار صريح.

#ifndef AppVersion
  #error "مرّر /DAppVersion=<x.y.z> (build.py يفعل ذلك)"
#endif

#define AppName "Raf"
#define AppDisplayName "رفّ لإدارة المتاجر"
#define Publisher "Sting Systems"
#define WebView2Installer "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
#define WebView2ClientKey "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

[Setup]
AppId={{2F9DF28D-0D25-46C6-8B5A-12EB408A7816}
AppName={#AppDisplayName}
AppVersion={#AppVersion}
AppVerName={#AppDisplayName} {#AppVersion}
AppPublisher={#Publisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppDisplayName}
DisableProgramGroupPage=yes
; مستخدم عادي يستطيع التثبيت (لنفسه)؛ المسؤول يختار التثبيت للجميع.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=Output
OutputBaseFilename=RafSetup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
UninstallDisplayName={#AppDisplayName}
UninstallDisplayIcon={app}\Raf.exe
CloseApplications=yes

[Languages]
; Inno Setup 6 لا يشحن ملف لغة عربياً رسمياً؛ واجهة المثبّت بالإنجليزية حتى تُضمَّن ترجمة عربية
; معتمدة في installer/ (انظر KNOWN_LIMITS.md). نصوص التطبيق نفسه عربية.
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "..\dist\Raf\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "redist\{#WebView2Installer}"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWebView2

[Dirs]
; مجلد البيانات المشترك. بصلاحية المسؤول يُمنح كل المستخدمين حق التعديل؛
; بصلاحية مستخدم عادي يُنشأ بلا تغيير صلاحيات (Users يملكون إنشاء مجلدات في ProgramData افتراضياً).
Name: "{commonappdata}\RafStore"; Permissions: users-modify; Flags: uninsneveruninstall; Check: IsAdminInstallMode
Name: "{commonappdata}\RafStore"; Flags: uninsneveruninstall; Check: not IsAdminInstallMode

[Icons]
Name: "{autoprograms}\{#AppDisplayName}"; Filename: "{app}\Raf.exe"
Name: "{autodesktop}\{#AppDisplayName}"; Filename: "{app}\Raf.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Run]
; WebView2 Evergreen offline، صامت، قبل أول تشغيل. يثبّت لكل الجهاز أو للمستخدم حسب الصلاحية.
Filename: "{tmp}\{#WebView2Installer}"; Parameters: "/silent /install"; StatusMsg: "تثبيت مكوّن العرض (WebView2)…"; Check: NeedsWebView2; Flags: waituntilterminated
Filename: "{app}\Raf.exe"; Description: "{cm:LaunchProgram,{#AppDisplayName}}"; Flags: nowait postinstall skipifsilent

[Code]
function WebView2Version(Root: Integer; Key: String): String;
begin
  if not RegQueryStringValue(Root, Key, 'pv', Result) then
    Result := '';
end;

function NeedsWebView2: Boolean;
var
  V: String;
begin
  V := WebView2Version(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{#WebView2ClientKey}');
  if (V = '') or (V = '0.0.0.0') then
    V := WebView2Version(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{#WebView2ClientKey}');
  Result := (V = '') or (V = '0.0.0.0');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{commonappdata}\RafStore');
    if DirExists(DataDir) and not UninstallSilent then
      if MsgBox('هل تريد حذف بيانات المتجر نهائياً من هذا الجهاز؟' + #13#10 +
                'المبيعات والعملاء والنسخ الاحتياطية في ' + DataDir + #13#10#13#10 +
                'الإجابة الافتراضية «لا» تُبقي البيانات لإعادة التثبيت لاحقاً.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
