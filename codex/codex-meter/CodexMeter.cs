using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Automation;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using Microsoft.Win32;

class WindowUsage {
    public string label, reset;
    public double percent;
    public bool expired;
}
class Usage {
    public string state, turnIn, turnOut, turnCost, totalIn, totalOut, totalCost;
    public bool observed;
    public WindowUsage[] windows;
}
class Sample {
    public IntPtr host;
    public Rectangle anchor;
    public float scale;
    public Usage data;
}
class Meter : Form {
    delegate bool EnumWindowCallback(IntPtr hwnd, IntPtr param);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowCallback callback,IntPtr param);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h,uint command);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h,StringBuilder name,int size);
    [DllImport("user32.dll",EntryPoint="SetWindowLongPtrW")] static extern IntPtr SetWindowLongPtr(IntPtr h,int index,IntPtr value);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr h,int attr,out int value,int size);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out int id);
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr h);
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr z, int x, int y, int w, int height, uint flags);
    const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run", RunName = "CodexUsageMeter";
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
    readonly IntPtr host;
    Process worker;
    Sample current;
    bool busy, quitting;
    DateTime nextScan;
    string lastTitle;
    DateTime nextRead;
    Usage lastUsage;
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams { get {
        var cp = base.CreateParams;
        cp.ExStyle |= 0x08000000 | 0x20 | 0x80 | 0x80000;
        return cp;
    }}
    static bool AutoStarts() {
        using (var key = Registry.CurrentUser.OpenSubKey(RunKey))
            return key != null && Object.Equals(key.GetValue(RunName), "\"" + Application.ExecutablePath + "\"");
    }
    static void SetAutoStart(bool enable) {
        using (var key = Registry.CurrentUser.CreateSubKey(RunKey)) {
            if (enable) key.SetValue(RunName, "\"" + Application.ExecutablePath + "\"");
            else if (AutoStarts()) key.DeleteValue(RunName, false);
        }
    }
    Meter(IntPtr host) {
        this.host = host;
        Text = "Codex 사용량 표시";
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        AutoScaleMode = AutoScaleMode.None;
        DoubleBuffered = true;
        BackColor = Color.FromArgb(34,35,35);
        Opacity = .99;
        SetWindowLongPtr(Handle,-8,host);
        timer.Interval = 450;
        timer.Tick += delegate { Tick(); };
        timer.Start();
    }
    protected override void Dispose(bool disposing) {
        if (disposing && !quitting) {
            quitting = true;
            timer.Dispose();
            if (!busy) StopWorker();
        }
        base.Dispose(disposing);
    }
    void StopWorker() {
        var p = worker;
        worker = null;
        if (p == null) return;
        try { p.StandardInput.Close(); } catch (InvalidOperationException) {}
        try { if (!p.HasExited) p.Kill(); } catch (InvalidOperationException) {}
        p.Dispose();
    }
    Usage ReadUsage(string title) {
        if (title == lastTitle && DateTime.UtcNow < nextRead && lastUsage != null) return lastUsage;
        if (worker == null || worker.HasExited) {
            StopWorker();
            var info = new ProcessStartInfo(@"__PYTHON__", "-I -u \"" + Path.Combine(Application.StartupPath,"meter_data.py") + "\"");
            info.CreateNoWindow = true;
            info.UseShellExecute = false;
            info.RedirectStandardInput = info.RedirectStandardOutput = true;
            worker = Process.Start(info);
        }
        worker.StandardInput.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(title)));
        worker.StandardInput.Flush();
        var read = worker.StandardOutput.ReadLineAsync();
        if (!read.Wait(8000) || read.Result == null) {
            StopWorker();
            throw new IOException("Usage data unavailable");
        }
        lastUsage = json.Deserialize<Usage>(read.Result);
        lastTitle = title;
        nextRead = DateTime.UtcNow.AddSeconds(1.5);
        return lastUsage;
    }
    static bool Supported(IntPtr h) {
        if (h == IntPtr.Zero || IsIconic(h)) return false;
        int id;
        GetWindowThreadProcessId(h,out id);
        using (var p = Process.GetProcessById(id)) {
            if (p.ProcessName != "ChatGPT" && p.ProcessName != "Codex") return false;
            return p.MainModule.FileName.IndexOf(@"\OpenAI.Codex_",StringComparison.OrdinalIgnoreCase) >= 0;
        }
    }
    Sample Probe(IntPtr host) {
        var root = AutomationElement.FromHandle(host);
        var edits = root.FindAll(TreeScope.Descendants, new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Edit));
        foreach (AutomationElement edit in edits) {
            var walker = TreeWalker.RawViewWalker;
            var body = walker.GetParent(edit);
            if (body == null || !body.Current.ClassName.Contains("ComposerLayoutBody")) continue;
            var box = walker.GetParent(body);
            if (box == null || edit.Current.IsOffscreen) continue;
            var rect = box.Current.BoundingRectangle;
            if (rect.IsEmpty || rect.Width < 150 || rect.Height < 1) continue;
            var doc = box;
            bool hasTranscript=false;
            while (doc != null && doc.Current.ControlType != ControlType.Document) {
                if(doc.Current.ClassName.Contains("thread-scroll-layout")) hasTranscript=true;
                doc = walker.GetParent(doc);
            }
            if (doc == null || String.IsNullOrEmpty(doc.Current.Name)) continue;
            string title=doc.Current.Name;
            bool fresh=!hasTranscript && (title=="ChatGPT" || title=="Codex" || title=="새 채팅" || title=="New chat");
            var usage = ReadUsage(fresh ? "\0new-chat" : title);
            return new Sample { host = host, anchor = Rectangle.FromLTRB((int)rect.Left,(int)rect.Top,(int)rect.Right,(int)rect.Bottom),
                scale = Math.Max(1f, GetDpiForWindow(host)/96f), data = usage };
        }
        return null;
    }
    async void Tick() {
        if (busy || DateTime.UtcNow < nextScan) return;
        int cloaked;
        if (!IsWindowVisible(host) || IsIconic(host) || (DwmGetWindowAttribute(host,14,out cloaked,4)==0 && cloaked!=0)) {
            Hide(); current=null; return;
        }
        busy = true;
        try {
            var sample = await Task.Run(() => Probe(host));
            if (quitting) return;
            if (sample == null) { Hide(); current = null; return; }
            current = sample;
            var bounds = MeterBounds(sample);
            if (!Screen.AllScreens.Any(screen=>screen.Bounds.IntersectsWith(bounds))) { Hide(); return; }
            if (!Visible || Bounds != bounds) {
                Bounds = bounds;
                using(var path = RoundRect(bounds.Width,bounds.Height,8*sample.scale)) {
                    var old = Region;
                    Region = new Region(path);
                    if (old != null) old.Dispose();
                }
                // Directly above its own host, including when two Codex windows are side by side.
                var aboveHost=GetWindow(host,3);
                Show();
                if (aboveHost!=Handle) SetWindowPos(Handle,aboveHost,bounds.X,bounds.Y,bounds.Width,bounds.Height,0x0010|0x0200|0x0040);
            }
            Invalidate();
        } catch (Exception) {
            if (!quitting) { Hide(); current = null; }
        } finally { busy = false; if (quitting) StopWorker(); nextScan = DateTime.UtcNow.AddMilliseconds(current == null ? 750 : 450); }
    }
    const float WrapWidth = 475;
    static int LayoutHeight(Sample sample, float width) {
        int count = (sample.data.windows ?? new WindowUsage[0]).Length;
        int columns = width >= 620 ? 2 : 1;
        int rows = Math.Max(1,(count+columns-1)/columns);
        return 8 + (width < WrapWidth ? 32 : 16) + 16*rows;
    }
    static Rectangle MeterBounds(Sample sample) {
        var a = sample.anchor;
        int height = Math.Max(1,(int)Math.Min(Math.Ceiling(LayoutHeight(sample,a.Width/sample.scale)*sample.scale),a.Height*.85));
        return new Rectangle(a.Left,a.Top-height-(int)Math.Ceiling(4*sample.scale),a.Width,height);
    }
    static GraphicsPath RoundRect(float w,float h,float r) {
        var p = new GraphicsPath(); float d = r*2;
        p.AddArc(0,0,d,d,180,90); p.AddArc(w-d-1,0,d,d,270,90);
        p.AddArc(w-d-1,h-d-1,d,d,0,90); p.AddArc(0,h-d-1,d,d,90,90);
        p.CloseFigure(); return p;
    }
    static readonly Color Muted=Color.FromArgb(174,179,176), Value=Color.FromArgb(196,200,198),
        Mint=Color.FromArgb(173,192,180), Gold=Color.FromArgb(199,185,156);
    static float DrawText(Graphics g,string text,float x,float y,float size,Color color,bool bold=false) {
        using(var font=new Font("Malgun Gothic",size,bold?FontStyle.Bold:FontStyle.Regular,GraphicsUnit.Pixel))
        using(var brush=new SolidBrush(color)) {
            g.DrawString(text,font,brush,x,y,StringFormat.GenericTypographic);
            return x+g.MeasureString(text,font,1000,StringFormat.GenericTypographic).Width;
        }
    }
    static float Group(Graphics g,float x,float y,string label,string input,string output,string cost,Color color,bool compact) {
        x=DrawText(g,label,x,y+1,12,color)+7;
        x=DrawText(g,"입력",x,y+1,12,Muted)+3;
        x=DrawText(g,input,x,y,13,Value)+7;
        x=DrawText(g,"출력",x,y+1,12,Muted)+3;
        x=DrawText(g,output,x,y,13,Value)+7;
        x=DrawText(g,compact?"약":"예상",x,y+1,12,Muted)+3;
        return DrawText(g,cost,x,y,13,Gold);
    }
    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e); if(current == null) return;
        var g=e.Graphics; float dpi=current.scale;
        g.ScaleTransform(dpi,dpi);
        g.TextRenderingHint=TextRenderingHint.AntiAliasGridFit;
        g.SmoothingMode=SmoothingMode.AntiAlias;
        float w=ClientSize.Width/dpi, h=ClientSize.Height/dpi;
        using(var path=RoundRect(w,h,8)) using(var pen=new Pen(Color.FromArgb(47,50,48))) g.DrawPath(pen,path);
        var u=current.data;
        bool narrow=w<WrapWidth;
        // Fit long currency values and Korean fallback glyphs in a narrow composer.
        float factor=Math.Min(1f,(w-18)/(narrow?282f:515f));
        g.ScaleTransform(1, Math.Min(1f,h/LayoutHeight(current,w)));
        g.TranslateTransform(9,3);
        g.ScaleTransform(factor,1);
        float available=(w-18)/factor;
        float y=0;
        if(u.state!="ok") { DrawText(g,u.state,0,1,12,Muted); DrawText(g,"Codex 사용량",0,17,12,Mint); return; }
        string missing="—";
        float x=Group(g,0,y,"이번 요청",u.observed?u.turnIn:missing,u.observed?u.turnOut:missing,u.observed?u.turnCost:missing,Mint,narrow);
        if(narrow) {x=0; y+=16;} else {
            using(var pen=new Pen(Color.FromArgb(67,72,68))) g.DrawLine(pen,x+9,3,x+9,13);
            x+=19;
        }
        Group(g,x,y,"대화 누적",u.observed?u.totalIn:missing,u.observed?u.totalOut:missing,u.observed?u.totalCost:missing,Muted,narrow);
        y+=16;
        if(u.windows==null || u.windows.Length==0){DrawText(g,"한도 정보 대기",0,y,12,Muted);return;}
        bool paired=w>=620 && u.windows.Length>1;
        float cellWidth=paired?(available-20)/2:available;
        for(int index=0;index<u.windows.Length;index++) {
            var win=u.windows[index];
            float left=paired?(index%2)*(cellWidth+20):0;
            float rowY=y+(paired?index/2:index)*16;
            if(paired && index%2==1)
                using(var pen=new Pen(Color.FromArgb(67,72,68))) g.DrawLine(pen,left-10,rowY+3,left-10,rowY+13);
            x=DrawText(g,win.label,left,rowY,12,Muted)+7;
            if(!win.expired) {
                float used=(float)Math.Max(0,Math.Min(100,win.percent));
                using(var outline=new Pen(Color.FromArgb(105,117,110)))
                using(var fill=new SolidBrush(Mint)) for(int i=0;i<10;i++) {
                    g.DrawRectangle(outline,x+i*6,rowY+5,4,4);
                    float fraction=Math.Max(0,Math.Min(1,used/10-i));
                    if(fraction>0) g.FillRectangle(fill,x+i*6,rowY+5,4*fraction,4);
                }
                DrawText(g,win.percent.ToString("0.#")+"% 사용",x+65,rowY,12,Muted);
                string resetTime=win.label=="5시간 한도"
                    ? win.reset.Substring(win.reset.LastIndexOf(' ')+1)
                    : (paired?win.reset.Replace("월 ","/").Replace("일",""):win.reset);
                string reset="↻  "+resetTime+(paired?"":" 리셋");
                using(var f=new Font("Malgun Gothic",12,GraphicsUnit.Pixel))
                    x=left+cellWidth-g.MeasureString(reset,f,1000,StringFormat.GenericTypographic).Width;
                DrawText(g,reset,x,rowY,12,Muted);
            } else DrawText(g,"리셋 후 갱신 대기",x,rowY,12,Muted);
        }
    }
    [STAThread] static void Main(string[] args) {
        SetProcessDpiAwarenessContext(new IntPtr(-4));
        if(args.Contains("--autostart")) SetAutoStart(true);
        bool first;
        using(var mutex=new Mutex(true,@"Local\CodexUsageOverlay",out first)) {
            if(!first) return;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using(var app=new MeterWindows()) Application.Run(app);
        }
    }
    sealed class MeterWindows : ApplicationContext {
        readonly Dictionary<IntPtr,Meter> meters=new Dictionary<IntPtr,Meter>();
        readonly System.Windows.Forms.Timer scan=new System.Windows.Forms.Timer();
        readonly NotifyIcon tray=new NotifyIcon();
        readonly ContextMenuStrip menu=new ContextMenuStrip();
        public MeterWindows() {
            menu.Items.Add("Codex 사용량 · API 표준 단가 환산").Enabled=false;
            var startup=menu.Items.Add("Windows 로그인 때 시작") as ToolStripMenuItem;
            menu.Opening+=delegate {startup.Checked=AutoStarts();};
            startup.Click+=delegate {SetAutoStart(!AutoStarts());};
            menu.Items.Add("표시창 종료",null,delegate {ExitThread();});
            tray.ContextMenuStrip=menu; tray.Text="Codex 사용량 표시"; tray.Icon=SystemIcons.Information; tray.Visible=true;
            scan.Interval=1200; scan.Tick+=delegate {Discover();}; scan.Start(); Discover();
        }
        void Discover() {
            var found=new HashSet<IntPtr>();
            EnumWindows(delegate(IntPtr h,IntPtr unused) {
                if (!IsWindowVisible(h)) return true;
                var cls=new StringBuilder(64); GetClassName(h,cls,cls.Capacity);
                if(cls.ToString()!="Chrome_WidgetWin_1") return true;
                try {
                    if(meters.ContainsKey(h) || Supported(h)) found.Add(h);
                } catch(System.ComponentModel.Win32Exception) {} catch(InvalidOperationException) {} catch(ArgumentException) {}
                return true;
            },IntPtr.Zero);
            foreach(var h in meters.Keys.Where(h=>!found.Contains(h) || meters[h].IsDisposed).ToArray()) {
                meters[h].Dispose(); meters.Remove(h);
            }
            foreach(var h in found) if(!meters.ContainsKey(h)) meters.Add(h,new Meter(h));
        }
        protected override void Dispose(bool disposing) {
            if(disposing) {
                scan.Dispose(); tray.Dispose(); menu.Dispose();
                foreach(var meter in meters.Values) meter.Dispose();
            }
            base.Dispose(disposing);
        }
    }
}
