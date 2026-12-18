// Windows PowerShell loads this in memory. No app DLL, cwd or interpreter is
// kept open after the desktop exits. Delete only confirmed, installation-relative
// entries; open reparse points themselves and bind deletion to file handles.
using System;
using System.IO;
using System.Collections.Generic;
using System.ComponentModel;
using System.Security.Cryptography;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

public static class ClassCueEntries
{
    [StructLayout(LayoutKind.Sequential)]
    struct Info {
        public uint Attr;
        public System.Runtime.InteropServices.ComTypes.FILETIME Created, Access, Write;
        public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFile(string p, uint access, uint share, IntPtr sa,
                                            uint disposition, uint flags, IntPtr template);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle h, out Info info);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool SetFileInformationByHandle(SafeFileHandle h, int kind, ref int info, uint size);
    const uint Dir = 16, Reparse = 1024, Delete = 0x10000, Read = 0x80000000, Attr = 128;
    static Info Inspect(SafeFileHandle h) {
        Info i;
        if (!GetFileInformationByHandle(h, out i)) throw new Win32Exception();
        return i;
    }
    static SafeFileHandle Open(string p, uint access, uint sharing, bool optional) {
        // Long Windows paths without changing process-wide configuration.
        var h = CreateFile(@"\\?\" + p, access, sharing, IntPtr.Zero, 3,
                           0x02000000 | 0x00200000, IntPtr.Zero);
        if (h.IsInvalid) {
            int e = Marshal.GetLastWin32Error();
            h.Dispose();
            if (optional && (e == 2 || e == 3)) return null;
            throw new IOException(p + ": " + new Win32Exception(e).Message);
        }
        if ((Inspect(h).Attr & Reparse) != 0) {
            h.Dispose();
            throw new IOException("Link/junction preserved: " + p);
        }
        return h;
    }
    // Pin *every* ancestor against rename while the next component is opened.
    static void Under(string path, bool optional, Action action) {
        var parent = Path.GetDirectoryName(path);
        if (String.IsNullOrEmpty(parent)) { action(); return; }
        Under(parent, optional, delegate {
            using (var dir = Open(parent, Attr, 3, optional)) {
                if (dir == null) return;
                if ((Inspect(dir).Attr & Dir) == 0) throw new IOException("Not a directory: " + parent);
                action();
            }
        });
    }
    public static List<SafeFileHandle> Pin(string root, string expected) {
        var paths = new Stack<string>();
        for (string p = root; !String.IsNullOrEmpty(p); p = Path.GetDirectoryName(p)) paths.Push(p);
        var pins = new List<SafeFileHandle>();
        try {
            foreach (string p in paths) pins.Add(Open(p, Attr, 3, false));
            if (Identity(root) != expected) throw new IOException("Installation changed");
            return pins;
        } catch { foreach (var h in pins) h.Dispose(); throw; }
    }
    public static SafeFileHandle Lease(string p) {
        SafeFileHandle handle = null;
        Under(p, false, delegate {
            var h = CreateFile(@"\\?\" + p, Read | 0x40000000, 4, IntPtr.Zero, 4, 0x00200000, IntPtr.Zero);
            if (h.IsInvalid) { h.Dispose(); throw new IOException("Database in use: " + p); }
            if ((Inspect(h).Attr & (Reparse | Dir)) != 0) { h.Dispose(); throw new IOException("Unsafe database lease"); }
            handle = h;
        });
        return handle;
    }
    public static string FileId(string path) {
        string result = null;
        Under(path, true, delegate {
            using (var h = Open(path, Attr, 7, true)) {
                if (h != null) { var i = Inspect(h); result = i.Volume + ":" + i.IndexHigh + ":" + i.IndexLow; }
            }
        });
        return result;
    }
    public static void Verified(string path, string sha, string fileId, bool apply) {
        Under(path, true, delegate {
            VisitPinned(path, sha, false, false, apply, fileId);
        });
    }
    public static string PathIn(string root, string relative) {
        if (String.IsNullOrEmpty(relative) || Path.IsPathRooted(relative) ||
            relative.IndexOfAny(new char[] { ':', '*', '?', '"', '<', '>', '|', '\0' }) >= 0)
            throw new IOException("Invalid relative name");
        foreach (string s in relative.Replace('/', '\\').Split('\\')) {
            if (s == "" || s == "." || s == ".." || s.EndsWith(" ") || s.EndsWith("."))
                throw new IOException("Invalid relative name");
        }
        string p = Path.GetFullPath(Path.Combine(root, relative.Replace('/', '\\')));
        if (!p.StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase))
            throw new IOException("Outside installation");
        return p;
    }
    public static string Identity(string path) {
        if (path.StartsWith(@"\\") || !Path.IsPathRooted(path) || path != Path.GetFullPath(path) ||
            path == Path.GetPathRoot(path)) throw new IOException("Invalid installation directory");
        string id = null;
        Under(path, false, delegate {
            using (var h = Open(path, Attr, 3, false)) {
                var i = Inspect(h);
                if ((i.Attr & Dir) == 0) throw new IOException("Invalid installation directory");
                id = i.Volume + ":" + i.IndexHigh + ":" + i.IndexLow;
            }
        });
        return id;
    }
    public static void Visit(string path, string sha, bool tree, bool emptyOnly, bool apply) {
        Under(path, true, delegate { VisitPinned(path, sha, tree, emptyOnly, apply); });
    }
    static void VisitPinned(string path, string sha, bool tree, bool emptyOnly, bool apply, string fileId = null) {
        using (var h = Open(path, Attr | (sha.Length == 0 ? 0 : Read) | (apply ? Delete : 0),
                            sha.Length == 0 ? 3u : 1u, true)) {
            if (h == null) return; // idempotent: Inno or a previous pass already removed it.
            var i = Inspect(h);
            if (fileId != null && fileId != i.Volume + ":" + i.IndexHigh + ":" + i.IndexLow)
                throw new IOException("Entry was replaced: " + path);
            bool isDir = (i.Attr & Dir) != 0;
            if (isDir && !(tree || emptyOnly)) throw new IOException("Unexpected directory: " + path);
            if (!isDir && (tree || emptyOnly)) throw new IOException("Expected directory: " + path);
            if (sha.Length != 0) {
                // Borrow the handle; disposition is set on the SAME opened object.
                using (var borrow = new SafeFileHandle(h.DangerousGetHandle(), false))
                using (var s = new FileStream(borrow, FileAccess.Read))
                using (var hash = SHA256.Create()) {
                    if (!String.Equals(BitConverter.ToString(hash.ComputeHash(s)).Replace("-", ""), sha,
                                       StringComparison.OrdinalIgnoreCase))
                        throw new IOException("Changed file preserved: " + path);
                }
            }
            if (tree) {
                foreach (string entry in Directory.EnumerateFileSystemEntries(path)) {
                    bool subdir = (File.GetAttributes(entry) & FileAttributes.Directory) != 0;
                    VisitPinned(entry, "", subdir, false, apply);
                }
            }
            if (!apply) return;
            int remove = 1;
            if (!SetFileInformationByHandle(h, 4, ref remove, 4)) {
                int error = Marshal.GetLastWin32Error();
                if (emptyOnly && error == 145) return;
                // Windows 10 FileDispositionInfoEx: remove the directory entry
                // without modifying read-only attributes on other hard links.
                int flags = 1 | 16;
                if ((i.Attr & 1) != 0 && SetFileInformationByHandle(h, 21, ref flags, 4)) return; // contains foreign files
                throw new IOException(path + ": " + new Win32Exception(error).Message);
            }
        }
    }
}
