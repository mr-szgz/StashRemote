#ifdef TestBuild
#define Product "StashRemoteInstallerTest"
#define Options " --venv ""{localappdata}\StashRemoteInstallerTest\venv"""
#define LaunchOptions " --venv """"{localappdata}\StashRemoteInstallerTest\venv"""""
#else
#define Product "StashRemote"
#define Options ""
#define LaunchOptions ""
#endif

[Setup]
AppId={#Product}.Desktop
AppName={#Product}
AppVersion={#Version}
VersionInfoVersion={#Version}.0
AppPublisherURL=https://github.com/mr-szgz/StashRemote
DefaultDirName={localappdata}\Programs\{#Product}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
DisableProgramGroupPage=yes
OutputDir=..\dist\installer
OutputBaseFilename={#Product}-Windows-x64-Setup-{#Version}
WizardStyle=modern
SetupLogging=yes
ArchiveExtraction=full
CloseApplications=yes
SetupIconFile=..\assets\stashremote-clean.ico
UninstallDisplayIcon={app}\stashremote.ico

[Files]
Source: "..\assets\stashremote-clean.ico"; DestDir: "{app}"; DestName: "stashremote.ico"; Flags: ignoreversion
Source: "https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg"; DestDir: "{app}\runtime"; DestName: "python.zip"; ExternalSize: 39200793; Hash: "0eb85c2dfccccf1b17352de4c397f69194035b7d37149eacc16f1147d93de3b8"; Flags: external download extractarchive ignoreversion recursesubdirs createallsubdirs
Source: "..\dist\installer\StashRemote-Setup-{#Version}.pyz"; DestDir: "{app}"; DestName: "bootstrap.pyz"; Flags: ignoreversion; AfterInstall: InstallPackages

[Tasks]
Name: "startmenuicon"; Description: "Create a &Start Menu shortcut"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Icons]
Name: "{autoprograms}\{#Product}"; Filename: "{app}\runtime\tools\pythonw.exe"; Parameters: "-I ""{app}\bootstrap.pyz"" --run{#LaunchOptions}"; WorkingDir: "{app}"; IconFilename: "{app}\stashremote.ico"; Tasks: startmenuicon; Check: Installed
Name: "{autodesktop}\{#Product}"; Filename: "{app}\runtime\tools\pythonw.exe"; Parameters: "-I ""{app}\bootstrap.pyz"" --run{#LaunchOptions}"; WorkingDir: "{app}"; IconFilename: "{app}\stashremote.ico"; Tasks: desktopicon; Check: Installed

[Run]
Filename: "{app}\runtime\tools\pythonw.exe"; Parameters: "-I ""{app}\bootstrap.pyz"" --run{#LaunchOptions}"; Description: "{cm:LaunchProgram,{#Product}}"; Flags: postinstall nowait skipifsilent; Check: Installed

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\{#Product}\venv"
Type: filesandordirs; Name: "{app}\runtime"

[Code]
var
  BootstrapExitCode: Integer;

procedure InstallPackages;
begin
  WizardForm.StatusLabel.Caption := 'Installing Python packages...';
  ExecAndLogOutput(ExpandConstant('{app}\runtime\tools\python.exe'),
    ExpandConstant('-I -u "{app}\bootstrap.pyz"{#Options}'),
    ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, BootstrapExitCode, nil);
end;

function Installed: Boolean;
begin
  Result := BootstrapExitCode = 0;
end;

function GetCustomSetupExitCode: Integer;
begin
  Result := BootstrapExitCode;
end;
