Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "D:\Proyectos\Aleia"
WshShell.Run "pythonw.exe centinela_aleia.py", 0, False