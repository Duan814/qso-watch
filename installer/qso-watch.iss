#define AppName "QSO Watch"
#define AppVersion "0.1.3"
[Setup]
AppId={{A5C299B7-1DAB-4D1E-A029-8B0EC1C5A21D}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=QSO Watch contributors
DefaultDirName={localappdata}\Programs\QSO Watch
DefaultGroupName=QSO Watch
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release
OutputBaseFilename=QSO-Watch-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
LicenseFile=..\LICENSE
SetupIconFile=..\waw-icon.ico
UninstallDisplayIcon={app}\QSO-Watch.exe
CloseApplications=yes
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
[Files]
Source: "..\dist\QSO-Watch\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "udp-relay.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD-PARTY.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\USER-GUIDE.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\RELEASE-NOTES.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs
[Icons]
Name: "{group}\QSO Watch"; Filename: "{app}\QSO-Watch.exe"
Name: "{group}\QSO Watch UDP Relay"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\udp-relay.ps1"""; WorkingDir: "{app}"; Comment: "Forward WSJT-X UDP messages to two local ports"
Name: "{autodesktop}\QSO Watch"; Filename: "{app}\QSO-Watch.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\QSO-Watch.exe"; Description: "Launch QSO Watch"; Flags: nowait postinstall skipifsilent unchecked
