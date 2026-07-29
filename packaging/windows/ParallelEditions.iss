#define AppName "Parallel Editions"
#define AppVersion "0.1.0"
#define CoreDist "..\..\dist\Parallel Editions"
#define EngineDist "..\..\dist\ParallelEditionsAligner"

[Setup]
AppId={{7A6B7275-F904-4A25-9D04-64E4377F727C}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Parallel Editions
DefaultDirName={localappdata}\Programs\Parallel Editions
DefaultGroupName=Parallel Editions
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist\installer
OutputBaseFilename=ParallelEditions-{#AppVersion}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName=Parallel Editions

[Components]
Name: "core"; Description: "Parallel Editions Reader and library"; Types: full compact custom; Flags: fixed
#ifdef IncludeAligner
Name: "aligner"; Description: "Optional LaBSE/Bertalign Alignment Engine"; Types: full
#endif

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "{#CoreDist}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Components: core
#ifdef IncludeAligner
Source: "{#EngineDist}\*"; DestDir: "{app}\engine"; Flags: ignoreversion recursesubdirs createallsubdirs; Components: aligner
#endif

[Icons]
Name: "{group}\Parallel Editions"; Filename: "{app}\Parallel Editions.exe"
Name: "{autodesktop}\Parallel Editions"; Filename: "{app}\Parallel Editions.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Parallel Editions.exe"; Description: "Launch Parallel Editions"; Flags: nowait postinstall skipifsilent
