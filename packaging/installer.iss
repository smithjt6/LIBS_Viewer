; Inno Setup 6 installer script for LIBS Viewer (Windows x64).
;
; Builds a single clickable installer (`dist\LIBS_Viewer-<version>-Setup.exe`) that:
;   - Defaults to a per-user install (`%LOCALAPPDATA%\Programs\LIBS Viewer`) with NO admin prompt
;     required, while still allowing an admin to pick "Install for all users" if desired.
;   - Lets the user pick their install directory and optional Desktop shortcut.
;   - Preserves `%LOCALAPPDATA%\libs_viewer\nist_handbook.sqlite` across upgrades/uninstalls.
;   - Registers a clean Windows uninstaller with our custom icon.
;
; Build automatically via:
;   python scripts/build_exe.py --installer
; Or invoke Inno Setup directly (after `python scripts/build_exe.py`):
;   iscc /DAppVersion=0.2.0 packaging\installer.iss

#ifndef AppVersion
  #define AppVersion "0.2.0"
#endif

#define AppName "LIBS Viewer"
#define AppPublisher "John Smith (University of Utah)"
#define AppURL "https://github.com/smithjt6/LIBS_Viewer"
#define AppExeName "LIBS_Viewer.exe"
#define RepoRoot ".."
#define DistDir "..\dist\LIBS_Viewer"

[Setup]
; Stable GUID so future versions upgrade cleanly in-place instead of creating duplicate entries.
AppId={{8C3F4E12-9B6A-4D7E-A5C1-2F9E7B40D1A8}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases

; Per-user install by default (no admin rights needed on lab PCs), with option for all-users.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
AllowNoIcons=yes

; Architecture & minimum Windows version (Edge WebView2 is built into Windows 10/11).
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

; Show MIT license and let the user pick folder + optional shortcuts.
LicenseFile={#RepoRoot}\LICENSE
DisableDirPage=no
DisableProgramGroupPage=auto

; Branding & compression.
SetupIconFile={#RepoRoot}\src\libs_viewer\app\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes

; Output location (`dist\LIBS_Viewer-<version>-Setup.exe`).
OutputDir={#RepoRoot}\dist
OutputBaseFilename=LIBS_Viewer-{#AppVersion}-Setup

; Gracefully ask to close LIBS_Viewer.exe if upgrading while the app is open.
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; Bundle the entire PyInstaller --onedir output (`LIBS_Viewer.exe` + `_internal\`).
Source: "{#DistDir}\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#DistDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
