// Windows PowerShell loads this in memory. No app DLL, cwd or interpreter is
// kept open after the desktop exits. Delete only confirmed, installation-relative
// entries; open reparse points themselves and bind deletion to file handles.
using System;
using System.IO;
using System.Collections.Generic;
using System.ComponentModel;
using System.Security.Cryptography;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;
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
    sealed class PreservedLink : IOException {
        public PreservedLink(string p) : base("Link/junction preserved: " + p) {}
    }
    sealed class ChangedEntry : IOException {
        public ChangedEntry(string message) : base(message) {}
    }
    sealed class UnavailableEntry : IOException {
        public readonly int Code;
        public UnavailableEntry(string p, int code) : base(p + ": " + new Win32Exception(code).Message) { Code = code; }
    }
    static SafeFileHandle Open(string p, uint access, uint sharing, bool optional, bool volatileEntry = false) {
        // Long Windows paths without changing process-wide configuration.
        var h = CreateFile(@"\\?\" + p, access, sharing, IntPtr.Zero, 3,
                           0x02000000 | 0x00200000, IntPtr.Zero);
        if (h.IsInvalid) {
            int e = Marshal.GetLastWin32Error();
            h.Dispose();
            if ((optional && (e == 2 || e == 3)) || (volatileEntry && (e == 5 || e == 32 || e == 33 || e == 303))) return null;
            throw new UnavailableEntry(p, e);
        }
        if ((Inspect(h).Attr & Reparse) != 0) {
            h.Dispose();
            if (volatileEntry) return null;
            throw new PreservedLink(p);
        }
        return h;
    }
    // Pin *every* ancestor against rename while the next component is opened.
    static string Parent(string p) {
        if (p.Length <= 3) return null;
        int slash = p.LastIndexOf('\\');
        return slash <= 2 ? p.Substring(0, 3) : p.Substring(0, slash);
    }
    static void Under(string path, bool optional, Action action) {
        var parent = Parent(path);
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
        for (string p = root; !String.IsNullOrEmpty(p); p = Parent(p)) paths.Push(p);
        var pins = new List<SafeFileHandle>();
        try {
            foreach (string p in paths) pins.Add(Open(p, Attr, 3, false));
            if (Identity(root) != expected) throw new IOException("Installation changed");
            return pins;
        } catch { foreach (var h in pins) h.Dispose(); throw; }
    }
    // Use a Windows kernel object, not a lock file. Name it by actual
    // directory identity plus the user SID (not spelling/mapped path), so
    // the same user cannot run two recovery workers from different sessions.
    public sealed class WorkspaceLock : IDisposable {
        readonly Mutex gate;
        readonly List<SafeFileHandle> pins;
        public string DirectoryId { get; private set; }
        internal WorkspaceLock(Mutex gate, List<SafeFileHandle> pins, string directoryId) {
            this.gate = gate;
            this.pins = pins;
            DirectoryId = directoryId;
        }
        public void Dispose() {
            try { gate.ReleaseMutex(); }
            finally {
                gate.Dispose();
                foreach (var h in pins) h.Dispose();
            }
        }
    }
    public static WorkspaceLock TryLockWorkspace(string workspace) {
        string id = Identity(workspace);
        var pins = Pin(workspace, id);
        Mutex gate = null;
        bool held = false, passed = false;
        try {
            SecurityIdentifier sid;
            using (var user = WindowsIdentity.GetCurrent()) sid = user.User;
            string label;
            using (var hash = SHA256.Create()) {
                label = Convert.ToBase64String(hash.ComputeHash(Encoding.UTF8.GetBytes(sid.Value + ":" + id)))
                    .Replace('/', '_').Replace('+', '-');
            }
            var policy = new MutexSecurity();
            policy.SetOwner(sid);
            policy.SetAccessRuleProtection(true, false);
            policy.AddAccessRule(new MutexAccessRule(sid, MutexRights.FullControl, AccessControlType.Allow));
            bool created;
            gate = new Mutex(false, @"Global\ClassCue-AI.Uninstall." + label, out created, policy);
            var actual = gate.GetAccessControl();
            var rules = actual.GetAccessRules(true, true, typeof(SecurityIdentifier));
            if (!sid.Equals(actual.GetOwner(typeof(SecurityIdentifier))) || rules.Count != 1)
                throw new UnauthorizedAccessException("Uninstall transaction mutex has unexpected ownership.");
            var ownerRule = rules[0] as MutexAccessRule;
            if (ownerRule == null || !sid.Equals(ownerRule.IdentityReference) || ownerRule.IsInherited
                    || ownerRule.AccessControlType != AccessControlType.Allow
                    || ownerRule.MutexRights != MutexRights.FullControl)
                throw new UnauthorizedAccessException("Uninstall transaction mutex has unexpected access.");
            try { held = gate.WaitOne(0); }
            catch (AbandonedMutexException) { held = true; } // re-read the durable record while holding it
            if (!held) return null;
            var result = new WorkspaceLock(gate, pins, id);
            passed = true;
            return result;
        } finally {
            if (!passed) {
                if (held) gate.ReleaseMutex();
                if (gate != null) gate.Dispose();
                foreach (var h in pins) h.Dispose();
            }
        }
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
    public sealed class Member {
        public string Name {get; set;}
        public string Id {get; set;}
        public bool Directory {get; set;}
    }
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
    struct FindData {
        public uint Attr;
        public System.Runtime.InteropServices.ComTypes.FILETIME Created, Access, Write;
        public uint SizeHigh, SizeLow, Reserved0, Reserved1;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=260)] public string Name;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=14)] public string Alternate;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr FindFirstFile(string p, out FindData d);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool FindNextFile(IntPtr h, out FindData d);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool FindClose(IntPtr h);
    static void Capture(string p, string rel, string expected, List<Member> result, Dictionary<string,string> versions = null) {
        // A live browser can unlink or exclusively lock a cache entry between
        // enumeration and inspection. Never adopt such a file later.
        using (var h = Open(p, Attr, 3, expected == null, expected == null)) {
            if (h == null) return;
            var i = Inspect(h);
            string id = i.Volume + ":" + i.IndexHigh + ":" + i.IndexLow;
            if (expected != null && id != expected) throw new IOException("Private directory changed: " + p);
            if ((i.Attr & Dir) != 0) {
                FindData d;
                IntPtr find = FindFirstFile(@"\\?\" + p + @"\*", out d);
                if (find == new IntPtr(-1)) {
                    int e=Marshal.GetLastWin32Error(); if(e!=2) throw new Win32Exception(e);
                } else try {
                    do {
                        if (d.Name=="." || d.Name==".." || (d.Attr & Reparse)!=0) continue;
                        Capture(p + "\\" + d.Name, rel.Length==0 ? d.Name : rel + "/" + d.Name, null, result, versions);
                    } while(FindNextFile(find, out d));
                    int error=Marshal.GetLastWin32Error(); if(error!=18) throw new Win32Exception(error);
                } finally { FindClose(find); }
            }
            if (versions != null) {
                if (versions.Count >= 100000) throw new IOException("Bootstrap file inventory too large.");
                if ((i.Attr & Dir) == 0) {
                    ulong size = ((ulong)i.SizeHigh << 32) | i.SizeLow;
                    ulong written = ((ulong)(uint)i.Write.dwHighDateTime << 32) | (uint)i.Write.dwLowDateTime;
                    versions.Add(rel, id + ":" + size + ":" + written);
                }
                return;
            }
            if (result.Count>=100000) throw new IOException("Private profile inventory too large.");
            result.Add(new Member { Name=rel, Id=id, Directory=(i.Attr & Dir)!=0 });
        }
    }
    // Bootstrap runs before a Python interpreter is necessarily available. Capture only
    // metadata, from the same non-link handle, without hashing every installed wheel.
    public static Dictionary<string,string> ProvisioningFiles(string path, string expectedId) {
        var versions=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        Under(path, false, delegate { Capture(path, "", expectedId, null, versions); });
        return versions;
    }
    public static List<Member> Snapshot(string path, string expectedId) {
        var members=new List<Member>();
        Under(path, false, delegate { Capture(path, "", expectedId, members); });
        return members;
    }
    public static void MemberAt(string path, string id, bool directory, bool apply) {
        try { Under(path, true, delegate { VisitPinned(path,"",false,directory,apply,id,true); }); }
        catch (PreservedLink) { } // a browser directory or ancestor was replaced; never follow it
    }
    public static bool UserFile(string path, string sha, string id, bool apply) {
        try {
            Under(path, true, delegate { VisitPinned(path,sha,false,false,apply,id); });
            return true;
        } catch (ChangedEntry) { return false; }
          catch (PreservedLink) { return false; }
          catch (UnavailableEntry e) {
              if (e.Code == 5 || e.Code == 32 || e.Code == 33 || e.Code == 303) return false;
              throw;
          }
    }
    public static void Verified(string path, string sha, string fileId, bool apply) {
        Under(path, true, delegate {
            VisitPinned(path, sha, false, false, apply, fileId);
        });
    }
    public static string Hash(string path) {
        string result = null;
        Under(path, false, delegate {
            using (var h = Open(path, Attr | Read, 1, false))
            using (var borrow = new SafeFileHandle(h.DangerousGetHandle(), false))
            using (var stream = new FileStream(borrow, FileAccess.Read))
            using (var hash = SHA256.Create()) {
                result = BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "");
            }
        });
        return result;
    }
    public static string PathIn(string root, string relative) {
        if (String.IsNullOrEmpty(relative) || Path.IsPathRooted(relative) ||
            relative.IndexOfAny(new char[] { ':', '*', '?', '"', '<', '>', '|', '\0' }) >= 0)
            throw new IOException("Invalid relative name");
        foreach (string s in relative.Replace('/', '\\').Split('\\')) {
            if (s == "" || s == "." || s == ".." || s.EndsWith(" ") || s.EndsWith("."))
                throw new IOException("Invalid relative name");
        }
        string p = root + "\\" + relative.Replace('/', '\\');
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
    static void VisitPinned(string path, string sha, bool tree, bool emptyOnly, bool apply, string fileId = null, bool preserveReplacement = false) {
        using (var h = Open(path, Attr | (sha.Length == 0 ? 0 : Read) | (apply ? Delete : 0),
                            sha.Length == 0 ? 3u : 1u, true)) {
            if (h == null) return; // idempotent: Inno or a previous pass already removed it.
            var i = Inspect(h);
            if (fileId != null && fileId != i.Volume + ":" + i.IndexHigh + ":" + i.IndexLow) {
                if (preserveReplacement) return;
                throw new ChangedEntry("Entry was replaced: " + path);
            }
            bool isDir = (i.Attr & Dir) != 0;
            if (isDir && !(tree || emptyOnly)) throw new ChangedEntry("Unexpected directory: " + path);
            if (!isDir && (tree || emptyOnly)) throw new IOException("Expected directory: " + path);
            if (sha.Length != 0) {
                // Borrow the handle; disposition is set on the SAME opened object.
                using (var borrow = new SafeFileHandle(h.DangerousGetHandle(), false))
                using (var s = new FileStream(borrow, FileAccess.Read))
                using (var hash = SHA256.Create()) {
                    if (!String.Equals(BitConverter.ToString(hash.ComputeHash(s)).Replace("-", ""), sha,
                                       StringComparison.OrdinalIgnoreCase))
                        throw new ChangedEntry("Changed file preserved: " + path);
                }
            }
            if (tree) throw new IOException("A private tree requires a frozen entry inventory.");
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
