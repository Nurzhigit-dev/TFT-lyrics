' Starts the lyrics bridge without a console window (output goes to bridge.log).
' To run it automatically when Windows starts: press Win+R, type  shell:startup
' and put a shortcut to this file into the folder that opens.
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = here
sh.Run "pythonw """ & here & "\lyrics_bridge.py"" --quiet", 0, False
