using System;
using System.IO;
using Continuum;

class WatchTests {
    static void Check(bool ok,string name) { if(!ok) throw new Exception(name); }
    static void Main(string[] args) {
        var c=new Cycle();
        Check(c.Tick(1,0,"none")=="idle","offline");
        Check(c.Tick(10,-1,"none")=="unknown","uncertain");
        Check(c.Tick(100,2,"none")=="launch","start");
        string id=c.Id;
        Check(c.Tick(150,2,"none")=="starting","do not duplicate");
        Check(c.Tick(200,1,"auto")=="linked","ack");
        Check(c.Tick(300,0,"auto")=="grace","grace");
        Check(c.Tick(45299,0,"auto")=="grace","early");
        Check(c.Tick(45300,1,"auto")=="linked" && c.Id==id,"resume");
        c.Tick(50000,0,"auto");
        Check(c.Tick(95000,0,"busy")=="waiting","pending");
        Check(c.Tick(95500,0,"auto")=="release","release");
        Check(c.Tick(96000,0,"none")=="idle","done");
        Check(c.Tick(97000,1,"manual")=="manual" && c.Id!=id,"reuse");
        c.Tick(98000,0,"manual");
        Check(c.Tick(145000,0,"manual")=="idle","leave manual");
        c.Tick(150000,1,"none");
        Check(c.Tick(151000,1,"quit")=="suppressed","explicit quit");
        Check(c.Tick(180000,1,"none")=="suppressed","no reopen");
        c.Tick(181000,0,"none");
        c.Tick(226000,0,"none");
        Check(c.Tick(228000,1,"none")=="launch","new cycle");
        for(int n=0;n<3;n++) {
            long t=230000+n*8000;
            c.Tick(t,1,"auto");
            Check(c.Tick(t+100,1,"none")== (n==2?"failed":"backoff"),"failure count");
            if(n==2) break;
            Check(c.Tick(t+5099,1,"none")=="backoff","retry early");
            Check(c.Tick(t+5100,1,"none")=="launch","retry");
        }
        Check(c.Tick(350000,1,"none")=="failed","limit");
        Check(!CodexClients.Package("OpenAI.Codex_1_x64__other"),"wrong publisher");
        Check(!CodexClients.Package("ChatGPT.exe"),"name alone");
        if(args.Length==1) {
            int count=new CodexClients(args[0],"","").Count();
            Console.WriteLine("approved desktop count: "+count);
        }
        Console.WriteLine("cycle assertions passed");
    }
}
