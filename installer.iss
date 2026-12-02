#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppName=JAY PC Agent
AppVersion={#AppVersion}
AppPublisher=SugaredHat
DefaultDirName={autopf}\JAY PC Agent
DefaultGroupName=JAY PC Agent
DisableProgramGroupPage=yes
OutputDir=Output
OutputBaseFilename=JAY-PC-Agent-Setup
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
CloseApplicationsFilter=*.exe
RestartApplications=no
AppMutex=JayPcAgentMutex
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\JAY PC Agent.exe

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"
Name: "startup"; Description: "Start JAY when Windows starts (in the tray)"; GroupDescription: "Startup:"

[Registry]
; autostart-v1: same value the in-app Settings switch reads/writes
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "JAY PC Agent"; ValueData: """{app}\JAY PC Agent.exe"" --tray"; Tasks: startup; Flags: uninsdeletevalue

[Files]
Source: "dist\JAY PC Agent\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion restartreplace uninsrestartdelete

[Icons]
Name: "{group}\JAY PC Agent"; Filename: "{app}\JAY PC Agent.exe"
Name: "{userdesktop}\JAY PC Agent"; Filename: "{app}\JAY PC Agent.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\JAY PC Agent.exe"; Description: "Launch JAY PC Agent"; Flags: nowait postinstall skipifsilent
