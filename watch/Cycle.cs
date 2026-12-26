using System;
using System.Collections.Generic;

namespace Continuum {
    // No Windows, UI or archive dependencies. Time is supplied in milliseconds.
    public sealed class Cycle {
        public const long Grace = 45000, Retry = 5000;
        public string Id = "-", Last = "idle";
        public long Absent, Next, Pending;
        public bool Suppressed, Owned;
        public readonly List<long> Failures = new List<long>();

        public void Crash(long now) {
            Failures.RemoveAll(t => now - t >= 60000);
            Failures.Add(now);
            Next = now + Retry;
            Pending = 0;
            Owned = false;
            if (Failures.Count >= 3) Suppressed = true;
        }

        public string Tick(long now, int count, string owner) {
            if (owner=="quit" && (Id!="-" || count>0)) {
                Suppressed=true; Owned=false; Pending=0;
            }
            if (count<0) { Absent=0; return Last="unknown"; }
            if (count==0) {
                if (Id=="-") return Last="idle";
                if (Absent==0) Absent=now;
                if (now-Absent<Grace) return Last="grace";
                if ((owner=="auto" || owner=="busy") && !Suppressed)
                    return Last=owner=="busy" ? "waiting" : "release";
                Id="-"; Absent=Next=Pending=0; Suppressed=Owned=false; Failures.Clear();
                return Last="idle";
            }
            if (Id=="-") Id=Guid.NewGuid().ToString("N");
            Absent=0;
            if (Suppressed) return Last=Failures.Count>=3 ? "failed" : "suppressed";
            if (owner=="manual") { Pending=0; Owned=false; return Last="manual"; }
            if (owner=="auto" || owner=="busy") {
                Pending=0; Owned=true; return Last="linked";
            }
            if (owner=="starting") return Last="starting";
            if (Pending>0 && now-Pending<15000) return Last="starting";
            if (Owned || Pending>0) Crash(now);
            if (Suppressed) return Last="failed";
            if (now<Next) return Last="backoff";
            Pending=now;
            return Last="launch";
        }
    }
}
