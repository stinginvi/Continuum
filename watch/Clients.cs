using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Security.Cryptography;
using System.Text;

namespace Continuum {
    public interface IClients { int Count(); }

    internal static class Native {
        [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
        internal struct Entry {
            public uint size,usage,pid;
            public UIntPtr heap;
            public uint module,threads,parent;
            public int priority;
            public uint flags;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=260)] public string name;
        }
        [DllImport("kernel32.dll")] internal static extern IntPtr CreateToolhelp32Snapshot(uint flags,int pid);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] internal static extern bool Process32FirstW(IntPtr snap,ref Entry entry);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] internal static extern bool Process32NextW(IntPtr snap,ref Entry entry);
        [DllImport("kernel32.dll")] internal static extern bool CloseHandle(IntPtr h);
        [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint rights,bool inherit,uint pid);
        [DllImport("kernel32.dll")] static extern bool ProcessIdToSessionId(uint pid,out uint sid);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern bool QueryFullProcessImageNameW(IntPtr h,uint flags,StringBuilder name,ref int size);
        [DllImport("advapi32.dll")] static extern bool OpenProcessToken(IntPtr process,int access,out IntPtr token);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern int GetPackageFullName(IntPtr process,ref uint size,StringBuilder name);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] internal static extern int GetPackagePathByFullName(string name,ref uint size,StringBuilder path);
        internal static readonly int Session=Process.GetCurrentProcess().SessionId;
        static readonly SecurityIdentifier Me=WindowsIdentity.GetCurrent().User;
        internal static bool Same(string a,string b) { return String.Equals(a,b,StringComparison.OrdinalIgnoreCase); }

        internal static int Inspect(uint pid,out string path,out string package,bool wantPackage) {
            path=package="";
            uint session;
            if(!ProcessIdToSessionId(pid,out session)) return -1;
            if(session!=Session) return 0;
            IntPtr h=OpenProcess(0x1000,false,pid);
            if(h==IntPtr.Zero) return -1;
            try {
                IntPtr t;
                if(!OpenProcessToken(h,8,out t)) return -1;
                try { using(var identity=new WindowsIdentity(t))
                    if(!Me.Equals(identity.User)) return 0; }
                finally { CloseHandle(t); }
                int n=32768;
                var b=new StringBuilder(n);
                if(!QueryFullProcessImageNameW(h,0,b,ref n)) return -1;
                path=Path.GetFullPath(b.ToString());
                if(wantPackage) {
                    uint size=512;
                    b.Length=0;
                    int rc=GetPackageFullName(h,ref size,b);
                    if(rc==15700) return 0;
                    if(rc!=0) return -1;
                    package=b.ToString();
                }
                return 1;
            } finally { CloseHandle(h); }
        }
    }

    // Only root processes are eligible. Ignore children and the embedded command-line server.
    public sealed class CodexClients : IClients {
        readonly string approved,cli,cliHash;
        public CodexClients(string full,string path,string hash) {
            approved=full; cli=path; cliHash=hash;
        }
        public static bool Package(string name) {
            return name.StartsWith("OpenAI.Codex_",StringComparison.Ordinal)
                && name.EndsWith("__2p2nqsd0c76g0",StringComparison.Ordinal);
        }
        static string Digest(string path) {
            using(var sha=SHA256.Create()) using(var stream=File.OpenRead(path))
                return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","").ToLowerInvariant();
        }
        string checkedCli="";
        long checkedTime;
        int Match(uint pid,bool desktop) {
            string path,pkg;
            int ok=Native.Inspect(pid,out path,out pkg,desktop);
            if(ok!=1) return ok;
            if(!desktop) {
                if(!Native.Same(path,cli)) return 0;
                long mt=File.GetLastWriteTimeUtc(path).Ticks;
                if(mt!=checkedTime) { checkedCli=Digest(path); checkedTime=mt; }
                return checkedCli==cliHash ? 1 : -1;
            }
            if(!Package(pkg)) return 0;
            if(!Native.Same(pkg,approved)) return -1;
            uint n=32768;
            var dir=new StringBuilder((int)n);
            if(Native.GetPackagePathByFullName(pkg,ref n,dir)!=0) return -1;
            return Native.Same(Path.Combine(dir.ToString(),"app","ChatGPT.exe"),path) ? 1 : 0;
        }
        public int Count() {
            var snap=Native.CreateToolhelp32Snapshot(2,0);
            if(snap==new IntPtr(-1)) return -1;
            try {
                var map=new Dictionary<uint,uint>();
                var targets=new Dictionary<uint,bool>();
                var e=new Native.Entry();
                e.size=(uint)Marshal.SizeOf(e);
                if(!Native.Process32FirstW(snap,ref e)) return -1;
                do {
                    map[e.pid]=e.parent;
                    bool desktop=Native.Same(e.name,"ChatGPT.exe");
                    if(desktop || (cli.Length>0 && Native.Same(e.name,"codex.exe")))
                        targets[e.pid]=desktop;
                } while(Native.Process32NextW(snap,ref e));
                int count=0;
                bool uncertain=false;
                foreach(var item in targets) {
                    uint parent=map[item.Key];
                    int depth=0;
                    while(parent!=0 && !targets.ContainsKey(parent) && depth++<48 && map.ContainsKey(parent))
                        parent=map[parent];
                    if(targets.ContainsKey(parent)) continue;
                    int result=Match(item.Key,item.Value);
                    if(result==1) count++;
                    if(result<0) uncertain=true;
                }
                return count==0 && uncertain ? -1 : count;
            } finally { Native.CloseHandle(snap); }
        }
    }
}
