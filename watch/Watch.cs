using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using Microsoft.Win32;

namespace Continuum {
    internal static class Watch {
        const string Version="life1";
        static readonly string Root=AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        static readonly string App=Path.Combine(Root,"Continuum.exe");
        static readonly int Pid=Process.GetCurrentProcess().Id;
#if LAB
        static readonly string Base=Path.Combine(Root,"fixture");
#else
        static readonly string Base=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Continuum","lifecycle");
#endif
        static readonly string Folder=Path.Combine(Base,Native.Session.ToString());
        static readonly string Policy=Path.Combine(Base,"follow.v1");
        static readonly string State=Path.Combine(Folder,"watch.v1");
        static readonly string Owner=Path.Combine(Folder,"main.v1");
        static string generation;
        static long observed;
        static readonly UTF8Encoding Utf8=new UTF8Encoding(false);
        static long Now() { return (DateTime.UtcNow.Ticks-621355968000000000L)/10000; }
        static string Decode(string s) { return Encoding.UTF8.GetString(Convert.FromBase64String(s)); }
        static string[] Read(string file) {
            if(!File.Exists(file) || new FileInfo(file).Length>32768) return new string[0];
            using(var stream=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))
            using(var reader=new StreamReader(stream,Utf8)) {
                var lines=new System.Collections.Generic.List<string>();
                string line;
                while((line=reader.ReadLine())!=null) lines.Add(line);
                return lines.ToArray();
            }
        }
        static void Put(string[] lines) {
            string tmp=State+"."+Pid+".tmp";
            File.WriteAllLines(tmp,lines,Utf8);
            for(int i=0;;i++) {
                try {
                    if(File.Exists(State)) File.Replace(tmp,State,null); else File.Move(tmp,State);
                    return;
                } catch(IOException) { if(i>=5) throw; }
                  catch(UnauthorizedAccessException) { if(i>=5) throw; }
                Thread.Sleep(12);
            }
        }
        static bool Registered() {
#if LAB
            return true;
#else
            const string run=@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run";
            return Native.Same(Registry.GetValue(run,"Continuum.Watch",null) as string,
                "\""+Path.Combine(Root,"continuum-watch.exe")+"\" --watch");
#endif
        }
        static Cycle Restore() {
            var c=new Cycle();
            var s=Read(State);
            if(s.Length!=13 || s[0]!=Version || s[1]!=generation) return c;
            observed=long.Parse(s[5]);
            c.Id=s[3]; c.Last=s[4]; c.Absent=long.Parse(s[6]); c.Next=long.Parse(s[7]);
            c.Pending=long.Parse(s[8]); c.Suppressed=s[9]=="1"; c.Owned=s[10]=="1";
            foreach(string f in s[11].Split(',')) if(f.Length>0) c.Failures.Add(long.Parse(f));
            return c;
        }
        static void Publish(Cycle c,int count) {
            observed=Now();
            Put(new[]{Version,generation,Pid.ToString(),c.Id,c.Last,observed.ToString(),
                c.Absent.ToString(),c.Next.ToString(),c.Pending.ToString(),
                c.Suppressed?"1":"0",c.Owned?"1":"0",String.Join(",",c.Failures),count.ToString()});
        }
        static string ReadOwner(Cycle cycle) {
            var m=Read(Owner);
            if(m.Length!=5 || m[0]!=Version || m[1]!=generation) return "none";
            if(m[4]=="quit") {
                if(m[3]!="-") return m[3]==cycle.Id ? "quit" : "none";
                // Exit before the first heartbeat. Consume at most once, never in a later cycle.
                long written=(File.GetLastWriteTimeUtc(Owner).Ticks-621355968000000000L)/10000;
                return written>observed && Now()-written<=6000 ? "quit" : "none";
            }
            if(m[4]=="done") return "none";
            string path,pkg;
            uint pid;
            if(!UInt32.TryParse(m[2],out pid)) return "none";
            if(Native.Inspect(pid,out path,out pkg,false)!=1 || !Native.Same(path,App)) return "none";
            if(m[4]=="manual" || m[3]!=cycle.Id) return "manual";
            return m[4]=="busy" ? "busy" : "auto";
        }
        static bool Allowed() {
            var p=Read(Policy);
            return p.Length==6 && p[0]==Version && p[1]==generation && Registered();
        }
        static void Run(string[] config) {
            Directory.CreateDirectory(Folder);
            var c=Restore();
            IClients targets=new CodexClients(config[3],Decode(config[4]),config[5]);
            using(var stop=new EventWaitHandle(false,EventResetMode.ManualReset,@"Local\Continuum.Stop."+generation)) {
                while(Allowed()) {
                    int count;
                    try { count=targets.Count(); } catch { count=-1; }
#if LAB
                    count=Int32.Parse(File.ReadAllText(Path.Combine(Base,"count")));
#endif
                    string owner;
                    try { owner=ReadOwner(c); }
                    catch(IOException) { Thread.Sleep(100); continue; }
                    catch(UnauthorizedAccessException) { Thread.Sleep(100); continue; }
                    string action=c.Tick(Now(),count,owner);
                    Publish(c,count);
                    if(action=="launch" && Allowed()) {
                        try {
                            var info=new ProcessStartInfo(App,"--follow "+generation+" "+c.Id);
                            info.WorkingDirectory=Root;
                            info.UseShellExecute=false;
                            info.CreateNoWindow=true;
                            info.WindowStyle=ProcessWindowStyle.Hidden;
                            using(var app=Process.Start(info)) {}
                        } catch { c.Crash(Now()); c.Last=c.Suppressed?"failed":"backoff"; Publish(c,count); }
                    }
                    if(stop.WaitOne(2000)) break;
                }
            }
        }
        [STAThread]
        public static int Main(string[] args) {
            try {
                if(args.Length!=1 || args[0]!="--watch") return 2;
                var p=Read(Policy);
                Guid id;
                if(p.Length!=6 || p[0]!=Version || !Guid.TryParseExact(p[1],"N",out id) ||
                   !Native.Same(Decode(p[2]),Root) || !CodexClients.Package(p[3]) || !Registered()) return 3;
                generation=p[1];
                bool created;
                using(var mutex=new Mutex(true,@"Local\Continuum.Watch."+generation,out created)) {
                    if(!created) return 0;
                    try { Run(p); } finally { mutex.ReleaseMutex(); }
                }
                return 0;
            } catch { return 4; }
        }
    }
}
