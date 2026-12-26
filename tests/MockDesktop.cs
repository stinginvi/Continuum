// Synthetic lifecycle peer only. Does not reference the production archive, UI or registry.
using System;
using System.IO;
using System.Diagnostics;
using System.Threading;
using System.Text;

class MockDesktop {
    static int Main(string[] args) {
        if(args.Length!=3 || args[0]!="--follow") return 1;
        var process=Process.GetCurrentProcess();
        string dir=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"fixture",process.SessionId.ToString());
        string main=Path.Combine(dir,"main.v1");
        string state=Path.Combine(dir,"watch.v1");
        var encoding=new UTF8Encoding(false);
        File.WriteAllLines(main,new[]{"life1",args[1],process.Id.ToString(),args[2],"auto"},encoding);
        File.AppendAllText(Path.Combine(dir,"seen"),"1");
        for(int n=0;n<1800;n++) {
            Thread.Sleep(100);
            string[] data;
            try { data=File.ReadAllLines(state,encoding); }
            catch(IOException) { continue; }
            catch(UnauthorizedAccessException) { continue; }
            if(data[3]==args[2] && data[4]=="release") return 0;
        }
        return 2;
    }
}
