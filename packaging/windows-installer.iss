#define AppName "AW Agent Focus"
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "."
#endif
#ifndef OutputDir
  #define OutputDir "."
#endif

[Setup]
AppId={{8D7EF2A0-2CC9-4A35-9A2A-CC7B6C4A4CF0}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=zhanghan02
AppPublisherURL=https://github.com/zhanghan02/aw-agent-focus
DefaultDirName={autopf}\AW Agent Focus
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=AW-Agent-Focus-Setup-{#AppVersion}-windows-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\AW-Agent-Focus.exe

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\AW-Agent-Focus.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\AW-Agent-Focus.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Run]
Filename: "{app}\AW-Agent-Focus.exe"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent
