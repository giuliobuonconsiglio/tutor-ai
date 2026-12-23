; Programma d'installazione di Tutor AI per Windows. Lo compila tools/win/pack.py (makensis).
; Non chiede i permessi di amministratore: tutto sta in %LOCALAPPDATA%\Tutor AI.
Unicode true
!include MUI2.nsh
!include LogicLib.nsh
!include x64.nsh
!include WinVer.nsh

!define CASA "$LOCALAPPDATA\Tutor AI"
!define REG "Software\Microsoft\Windows\CurrentVersion\Uninstall\Tutor AI"

Name "Tutor AI"
OutFile "${USCITA}"
RequestExecutionLevel user
InstallDir "${CASA}"
SetCompressor /SOLID lzma
ShowInstDetails show
BrandingText " "
VIProductVersion "${VERSIONE}.0.0.0"
VIAddVersionKey "ProductName" "Tutor AI"
VIAddVersionKey "FileDescription" "Installazione di Tutor AI"
VIAddVersionKey "FileVersion" "${VERSIONE}"
VIAddVersionKey "LegalCopyright" ""

!define MUI_ICON "${ICONA}"
!define MUI_UNICON "${ICONA}"
!define MUI_WELCOMEPAGE_TITLE "Installa Tutor AI"
!define MUI_WELCOMEPAGE_TEXT "Il tutor che ti ascolta ripetere e ti dice cosa ripassare.$\r$\n$\r$\nServono Internet e 6 GB liberi. L'installazione scarica i componenti: possono volerci 5-10 minuti.$\r$\n$\r$\nAlla fine si apre la Guida iniziale, che ti accompagna passo per passo."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Tutor AI è pronto"
!define MUI_FINISHPAGE_TEXT "Lo trovi sul Desktop e nel menu Start."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Apri Tutor AI"
!define MUI_FINISHPAGE_RUN_FUNCTION Apri
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Italian"

Function Apri
  SetOutPath "${CASA}"
  Exec '"${CASA}\ambiente\Scripts\pythonw.exe" "${CASA}\programma\tools\win\avvia.py"'
FunctionEnd

Function .onInit
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "Serve Windows 10 o 11 a 64 bit."
    Abort
  ${EndIf}
FunctionEnd

; Legge il numero di versione dal file indicato (0 se non c'è)
!macro Versione FILE VAR
  StrCpy ${VAR} 0
  ${If} ${FileExists} "${FILE}"
    FileOpen $9 "${FILE}" r
    FileRead $9 ${VAR}
    FileClose $9
    IntOp ${VAR} ${VAR} + 0
  ${EndIf}
!macroend

Section
  SetOutPath "${CASA}\strumenti"
  File "${RISORSE}\uv.exe"
  File "/oname=icona.ico" "${ICONA}"

  !insertmacro Versione "${CASA}\programma\VERSIONE" $0
  ${If} $0 < ${VERSIONE}
    RMDir /r "${CASA}\programma.nuovo"
    SetOutPath "${CASA}\programma.nuovo"
    File /r "${RISORSE}\programma\*"
    SetOutPath "${CASA}"
    ${IfNot} ${FileExists} "${CASA}\programma\VERSIONE"
      Rename "${CASA}\programma.nuovo" "${CASA}\programma"
    ${EndIf}                                ; altrimenti lo mette a posto avvia.py alla prossima apertura
  ${EndIf}
  SetOutPath "${CASA}"
  WriteUninstaller "${CASA}\Disinstalla.exe"

  System::Call 'kernel32::SetEnvironmentVariable(t "UV_PYTHON_INSTALL_DIR", t "${CASA}\strumenti\python")'
  System::Call 'kernel32::SetEnvironmentVariable(t "UV_CACHE_DIR", t "${CASA}\strumenti\cache")'
  System::Call 'kernel32::SetEnvironmentVariable(t "UV_NO_CONFIG", t "1")'
  System::Call 'kernel32::SetEnvironmentVariable(t "UV_NO_PROGRESS", t "1")'
  System::Call 'kernel32::SetEnvironmentVariable(t "UV_PYTHON_INSTALL_REGISTRY", t "0")'
  ${IfNot} ${FileExists} "${CASA}\ambiente\Scripts\pythonw.exe"
    DetailPrint "Scarico Python (passo 1 di 2)…"
    nsExec::ExecToLog '"${CASA}\strumenti\uv.exe" venv --clear --managed-python --python cpython-3.12-windows-x86_64-none "${CASA}\ambiente"'
    Pop $0
    ${If} $0 != 0
      Goto errore
    ${EndIf}
  ${EndIf}
  DetailPrint "Scarico i componenti (passo 2 di 2): possono servire 5-10 minuti…"
  nsExec::ExecToLog '"${CASA}\ambiente\Scripts\python.exe" -X utf8 "${CASA}\programma\tools\win\avvia.py" --prepara'
  Pop $0
  ${If} $0 != 0
    Goto errore
  ${EndIf}

  CreateShortcut "$DESKTOP\Tutor AI.lnk" "${CASA}\ambiente\Scripts\pythonw.exe" '"${CASA}\programma\tools\win\avvia.py"' "${CASA}\strumenti\icona.ico"
  CreateShortcut "$SMPROGRAMS\Tutor AI.lnk" "${CASA}\ambiente\Scripts\pythonw.exe" '"${CASA}\programma\tools\win\avvia.py"' "${CASA}\strumenti\icona.ico"
  WriteRegStr HKCU "${REG}" "DisplayName" "Tutor AI"
  WriteRegStr HKCU "${REG}" "DisplayIcon" "${CASA}\strumenti\icona.ico"
  WriteRegStr HKCU "${REG}" "UninstallString" '"${CASA}\Disinstalla.exe"'
  WriteRegDWORD HKCU "${REG}" "NoModify" 1
  WriteRegDWORD HKCU "${REG}" "NoRepair" 1
  Goto fine
  errore:
    SetDetailsView show
    MessageBox MB_ICONEXCLAMATION "L'installazione non è finita. Controlla la connessione a Internet e lo spazio sul disco (servono 6 GB), poi rilancia questo file: riprende da dove era." /SD IDOK
    SetErrorLevel 2
    Abort "Installazione non finita: rilancia questo file per riprendere."
  fine:
SectionEnd

Section "Uninstall"
  MessageBox MB_YESNO|MB_DEFBUTTON2|MB_ICONQUESTION "Vuoi cancellare anche i tuoi esami, le registrazioni e la chiave DeepSeek?$\r$\n$\r$\nScegli No se pensi di reinstallare Tutor AI." /SD IDNO IDNO tieni
    RMDir /r "${CASA}\data"
    Delete "${CASA}\.env"
  tieni:
  RMDir /r "${CASA}\programma"
  RMDir /r "${CASA}\programma.nuovo"
  RMDir /r "${CASA}\programma.vecchio"
  RMDir /r "${CASA}\ambiente"
  RMDir /r "${CASA}\strumenti"
  RMDir /r "${CASA}\modelli"
  RMDir /r "${CASA}\finestra"
  Delete "${CASA}\registro.txt"
  Delete "${CASA}\Disinstalla.exe"
  Delete "$DESKTOP\Tutor AI.lnk"
  Delete "$SMPROGRAMS\Tutor AI.lnk"
  RMDir "${CASA}"
  DeleteRegKey HKCU "${REG}"
SectionEnd
