; MultiFox installer (Inno Setup 6).
;
; Builds the single ready-to-run setup .exe SHAKEEL asked for: download,
; double-click, install, and a MultiFox icon appears on the desktop and
; in the Start menu. No ZIP, no manual extraction, no data in %TEMP%.
;
; Compiled on the CI runner from the PyInstaller (flet pack) output:
;   iscc /DAppVersion=<version from pyproject.toml> installer\multifox.iss
; AppVersion is passed in by the workflow so the installer and the app
; can never disagree about the version. Source paths are relative to
; this script's folder (installer/), so the flet-pack dist is one level up.
;
; Profiles, browser data and logs live in %APPDATA%\MultiFox (see
; src/core/config.py), NOT in the install folder — uninstalling keeps
; the user's profiles, and reinstalling finds them again.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "MultiFox"
#define AppPublisher "Shakeel Ahmad"
#define AppURL "https://www.smartkitly.store"
#define AppExeName "MultiFox.exe"

[Setup]
; NOTE: AppId is a fixed GUID (generated once, 2026-11-10). Never change
; it — Windows uses it to recognise upgrades of the same app.
AppId={{3e311e4c-feec-4661-b8ed-921e211f5601}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; 64-bit install: the flet-pack exe is x64, so this lands in
; C:\Program Files (not Program Files (x86)).
ArchitecturesInstallIn64BitMode=x64
OutputDir=output
OutputBaseFilename=MultiFox-{#AppVersion}-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\src\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
; The exe is unsigned (no code-signing certificate yet), so Windows
; SmartScreen will warn on first run — expected, not an install failure.
UninstallDisplayName={#AppName} {#AppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startmenuicon"; Description: "Create a Start menu icon"; GroupDescription: "{cm:AdditionalIcons}"
; NOTE: tasks are CHECKED by default — there is no "checked" flag in
; Inno Setup 6 (only "unchecked" opts out); Flags: checked on this
; line used to abort ISCC with "unknown flag" (Build Windows run
; 42844702410).

[Files]
; The flet-pack output folder: the single onefile MultiFox.exe (plus
; anything flet pack puts next to it). Nothing is left out — the app
; must run from {app} with no other folder present.
Source: "..\dist\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: startmenuicon
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
