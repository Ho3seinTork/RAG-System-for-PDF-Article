; Inno Setup script: dist\PDFArticleRAG-Setup-<version>.exe
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{4DC48934-573C-43A4-A23F-D1B280D15C19}
AppName=RAG System for PDF Article
AppVersion={#AppVersion}
AppPublisher=RAG System for PDF Article contributors
DefaultDirName={autopf}\RAG System for PDF Article
DefaultGroupName=RAG System for PDF Article
OutputDir=..\dist
OutputBaseFilename=PDFArticleRAG-Setup-{#AppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\PDFArticleRAG.exe
Compression=lzma2/ultra64
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern
LicenseFile=..\LICENSE

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\PDFArticleRAG\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\RAG System for PDF Article"; Filename: "{app}\PDFArticleRAG.exe"
Name: "{group}\Uninstall RAG System for PDF Article"; Filename: "{uninstallexe}"
Name: "{autodesktop}\RAG System for PDF Article"; Filename: "{app}\PDFArticleRAG.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PDFArticleRAG.exe"; Description: "{cm:LaunchProgram,RAG System for PDF Article}"; Flags: nowait postinstall skipifsilent

; Your library, settings and downloaded models live in %APPDATA%\PDFArticleRAG and are kept on uninstall.
