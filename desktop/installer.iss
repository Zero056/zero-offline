; Installs for the current user only, so no administrator password is needed.
; The site address comes from the file name given by the download button:
; Offline-Setup_erp.company.com_.exe   ("!" stands for ":", "!http" at the end for a site without https)
[Setup]
AppId={{6B0E5C1E-6E0F-4C27-9C5B-0FF1D1A5C0DE}-{#NAME}
AppName=Offline Desktop ({#NAME})
AppVersion={#VERSION}
AppPublisher=hazem
DefaultDirName={localappdata}\Programs\OfflineDesktop-{#NAME}
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#STAGE}\..\out
OutputBaseFilename=Offline-Setup-{#NAME}-{#VERSION}
SetupIconFile={#STAGE}\app\icon.ico
UninstallDisplayIcon={app}\app\icon.ico
Compression=lzma2/fast
SolidCompression=yes
LZMANumBlockThreads=6
LZMAUseSeparateProcess=yes
WizardStyle=modern
CloseApplications=yes
; Otherwise the program started at the end inherits a block on folder links, also those of the user's own folders.
RedirectionGuard=no

[InstallDelete]
; Old program files go; the user's data lives elsewhere and is never touched.
Type: filesandordirs; Name: "{app}\bench"
Type: filesandordirs; Name: "{app}\app"

[Files]
Source: "{#STAGE}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion createallsubdirs

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\main.py"" --site ""{code:SiteAddress}"""; WorkingDir: "{app}"; Description: "Set up now"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Messages]
ConfirmUninstall=Remove %1 from this PC?%n%nYour offline data, including work that has not been synced yet, stays in your user folder (AppData\Local\OfflineDesktop).

[Code]
function SiteAddress(Param: String): String;
var
  Name, Site: String;
  First: Integer;
begin
  Result := '';
  Name := ExtractFileName(ExpandConstant('{srcexe}'));
  First := Pos('_', Name);
  if First = 0 then Exit;
  Site := Copy(Name, First + 1, Length(Name));
  if Pos('_', Site) = 0 then Exit;
  Site := Copy(Site, 1, Pos('_', Site) - 1);
  if (Length(Site) > 5) and (Copy(Site, Length(Site) - 4, 5) = '!http') then
    Result := 'http://' + Copy(Site, 1, Length(Site) - 5)
  else
    Result := 'https://' + Site;
  StringChangeEx(Result, '!', ':', True);
end;

{ The shortcuts named after each site were made by the program, so the installer does not know them. }
procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Links: TArrayOfString;
  I: Integer;
begin
  if (Step = usUninstall) and LoadStringsFromFile(ExpandConstant('{app}\shortcuts.txt'), Links) then
    for I := 0 to GetArrayLength(Links) - 1 do
      if CompareText(ExtractFileExt(Links[I]), '.lnk') = 0 then DeleteFile(Links[I]);
end;
