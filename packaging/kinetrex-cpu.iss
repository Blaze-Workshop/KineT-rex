[Setup]
AppId={{7A9B5C2E-3F41-4D8A-9B62-000000000001}
AppName=KineT-rex
AppVerName=KineT-rex v1.0.0 (CPU Edition)
AppVersion=1.0.0
AppPublisher=BlazeWorkshop
AppPublisherURL=https://kinet-rex.pages.dev/
VersionInfoCompany=BlazeWorkshop
VersionInfoProductName=KineT-rex
VersionInfoDescription=KineT-rex Local AI Installer (CPU Edition)
VersionInfoCopyright=Copyright (C) 2026 BlazeWorkshop
VersionInfoVersion=1.0.0.0
VersionInfoProductVersion=1.0.0.0
DefaultDirName={autopf}\KineT-rex
DefaultGroupName=KineT-rex
DisableProgramGroupPage=yes
LicenseFile=LICENSE-BINARY.txt
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ChangesEnvironment=yes
Compression=lzma2/normal
SolidCompression=no
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll
WizardStyle=modern
OutputDir=..\dist\release
OutputBaseFilename=KineT-rex-v1.0.0-Setup-CPU
SetupIconFile=kinetrex.ico
UninstallDisplayIcon={app}\kinetrex.exe

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "addtopath"; Description: "Add KineT-rex to PATH (run kinetrex from any terminal)"; GroupDescription: "System Integration:"; Flags: unchecked

[Files]
Source: "..\dist\cpu\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: files; Name: "{app}\ggml-cuda.dll"
Type: files; Name: "{app}\cudart64_13.dll"
Type: files; Name: "{app}\cublas64_13.dll"
Type: files; Name: "{app}\cublasLt64_13.dll"

[Icons]
Name: "{group}\KineT-rex"; Filename: "{app}\kinetrex.exe"
Name: "{group}\Uninstall KineT-rex"; Filename: "{uninstallexe}"
Name: "{autodesktop}\KineT-rex"; Filename: "{app}\kinetrex.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\kinetrex.exe"; Description: "Launch KineT-rex"; Flags: nowait postinstall skipifsilent

[Code]
procedure AddDirToPath(const Dir: string);
var
  RootKey: Integer;
  SubKey: string;
  CurPath: string;
  UpperPath: string;
  UpperDir: string;
begin
  if IsAdminInstallMode then
  begin
    RootKey := HKLM;
    SubKey := 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment';
  end
  else
  begin
    RootKey := HKCU;
    SubKey := 'Environment';
  end;

  if not RegQueryStringValue(RootKey, SubKey, 'Path', CurPath) then
    CurPath := '';

  UpperPath := ';' + Uppercase(CurPath) + ';';
  UpperDir := ';' + Uppercase(Dir) + ';';
  if Pos(UpperDir, UpperPath) > 0 then
    Exit;

  if (CurPath <> '') and (CurPath[Length(CurPath)] <> ';') then
    CurPath := CurPath + ';';
  CurPath := CurPath + Dir;
  RegWriteExpandStringValue(RootKey, SubKey, 'Path', CurPath);
end;

procedure RemoveDirFromPath(const Dir: string);
var
  RootKey: Integer;
  SubKey: string;
  CurPath: string;
  Parts: string;
  P: Integer;
  UpperDir: string;
begin
  if IsAdminInstallMode then
  begin
    RootKey := HKLM;
    SubKey := 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment';
  end
  else
  begin
    RootKey := HKCU;
    SubKey := 'Environment';
  end;

  if not RegQueryStringValue(RootKey, SubKey, 'Path', CurPath) then
    Exit;

  Parts := ';' + CurPath + ';';
  UpperDir := ';' + Uppercase(Dir) + ';';
  P := Pos(UpperDir, Uppercase(Parts));
  while P > 0 do
  begin
    Delete(Parts, P, Length(Dir) + 1);
    P := Pos(UpperDir, Uppercase(Parts));
  end;

  if (Length(Parts) > 0) and (Parts[1] = ';') then
    Delete(Parts, 1, 1);
  if (Length(Parts) > 0) and (Parts[Length(Parts)] = ';') then
    Delete(Parts, Length(Parts), 1);

  RegWriteExpandStringValue(RootKey, SubKey, 'Path', Parts);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('addtopath') then
    AddDirToPath(ExpandConstant('{app}'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveDirFromPath(ExpandConstant('{app}'));
end;
