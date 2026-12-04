using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;

[assembly: AssemblyTitle("影之诗助手")]
[assembly: AssemblyDescription("影之诗助手控制台")]
[assembly: AssemblyProduct("影之诗助手")]
[assembly: AssemblyFileVersion("1.1.5.2")]
[assembly: AssemblyInformationalVersion("1.1.5.2")]

internal static class ConsoleHost
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadLibraryEx(string path, IntPtr reserved, uint flags);

    [DllImport("kernel32.dll", ExactSpelling = true)]
    private static extern IntPtr GetProcAddress(IntPtr module, string name);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int PythonMain(int count, IntPtr arguments);

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length < 2 || !Path.IsPathRooted(args[0]) || !File.Exists(args[0]))
            return 2;

        string python = args[0];
        FileVersionInfo version = FileVersionInfo.GetVersionInfo(python);
        string folder = Path.GetDirectoryName(python);
        string library = Path.Combine(folder, "python" + version.FileMajorPart + version.FileMinorPart + ".dll");
        // Use the DLL beside the configured interpreter and the standard Windows search directories.
        IntPtr module = File.Exists(library) ? LoadLibraryEx(library, IntPtr.Zero, 0x1100) : IntPtr.Zero;
        IntPtr entry = module != IntPtr.Zero ? GetProcAddress(module, "Py_Main") : IntPtr.Zero;
        if (entry == IntPtr.Zero)
            return RunInterpreter(python, args);

        Environment.SetEnvironmentVariable("SVWB_CONSOLE_HOST", Assembly.GetExecutingAssembly().Location);
        var pythonMain = (PythonMain)Marshal.GetDelegateForFunctionPointer(entry, typeof(PythonMain));
        IntPtr argv = Marshal.AllocHGlobal(IntPtr.Size * (args.Length + 1));
        IntPtr[] strings = new IntPtr[args.Length];
        try
        {
            for (int index = 0; index < args.Length; index++)
            {
                strings[index] = Marshal.StringToHGlobalUni(args[index]);
                Marshal.WriteIntPtr(argv, index * IntPtr.Size, strings[index]);
            }
            Marshal.WriteIntPtr(argv, args.Length * IntPtr.Size, IntPtr.Zero);
            return pythonMain(args.Length, argv);
        }
        finally
        {
            foreach (var value in strings)
                Marshal.FreeHGlobal(value);
            Marshal.FreeHGlobal(argv);
        }
    }

    private static int RunInterpreter(string python, string[] args)
    {
        var command = new StringBuilder();
        for (int index = 1; index < args.Length; index++)
        {
            if (index > 1) command.Append(' ');
            command.Append('"');
            int slashes = 0;
            foreach (char character in args[index])
            {
                if (character == '\\')
                {
                    slashes++;
                    continue;
                }
                command.Append('\\', slashes);
                if (character == '"') command.Append('\\', slashes + 1);
                command.Append(character);
                slashes = 0;
            }
            command.Append('\\', slashes * 2).Append('"');
        }
        using (var child = Process.Start(new ProcessStartInfo(python, command.ToString())
        {
            UseShellExecute = false,
            CreateNoWindow = true,
        }))
        {
            child.WaitForExit();
            return child.ExitCode;
        }
    }
}
