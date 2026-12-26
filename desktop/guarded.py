"""Developer check: runs another check the way an installer starts the program, with the Windows block on folder links.
guarded.py <check.py> [arguments]"""
import ctypes, subprocess, sys
flags = ctypes.c_uint32(1)
if not ctypes.windll.kernel32.SetProcessMitigationPolicy(16, ctypes.byref(flags), 4): sys.exit("this Windows version has no such block")
probe = "import ctypes; f = ctypes.c_uint32(); ctypes.windll.kernel32.GetProcessMitigationPolicy(ctypes.c_void_p(-1), 16, ctypes.byref(f), 4); print('block in the started program:', bool(f.value & 1), flush=True)"
subprocess.run([sys.executable, "-c", probe])
sys.exit(subprocess.run([sys.executable, *sys.argv[1:]]).returncode)
