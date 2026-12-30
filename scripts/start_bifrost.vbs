Option Explicit
' Launch start_bifrost.bat with a hidden window (no black CMD box).
' Launcher output is appended to data\logs\launcher.log for troubleshooting.
Dim shell, fso, scriptDir, rootDir, batPath, logDir, logPath, q, cmd
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
rootDir = fso.GetParentFolderName(scriptDir)
batPath = fso.BuildPath(scriptDir, "start_bifrost.bat")
logDir = fso.BuildPath(rootDir, "data\logs")
If Not fso.FolderExists(logDir) Then fso.CreateFolder logDir
logPath = fso.BuildPath(logDir, "launcher.log")
q = Chr(34)
cmd = "cmd.exe /s /c " & q & q & batPath & q & " >> " & q & logPath & q & " 2>&1" & q
shell.Run cmd, 0, False
