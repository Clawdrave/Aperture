using System.Globalization;
namespace Aperture;

// One visual per plot. Key positions retain absolute IDs even when the plot
// compresses the distance between two far-away keys.
abstract class PrismPlot : FrameworkElement {
    protected double W=>ActualWidth;
    protected double H=>ActualHeight;
    protected double Dpi=>VisualTreeHelper.GetDpi(this).PixelsPerDip;
    protected static double Unit(double v)=>double.IsFinite(v)?Math.Clamp(v,0,1):0;
    protected void Type(DrawingContext dc,string label,double x,double y,double cap,string color,double size=12,bool mono=false){
        if(cap<5)return;
        var t=new FormattedText(label,CultureInfo.CurrentUICulture,FlowDirection.LeftToRight,
            new Typeface(mono?Mono:Sans),size,Paint(color),Dpi){MaxTextWidth=cap,MaxLineCount=1,Trimming=TextTrimming.CharacterEllipsis,TextAlignment=TextAlignment.Center};
        dc.DrawText(t,new(x-cap/2,y-t.Height/2));
    }
    protected static void Dot(DrawingContext dc,Point p,double r,string color,double opacity=1){
        dc.PushOpacity(opacity);dc.DrawEllipse(Paint(color),null,p,r,r);dc.Pop();
    }
    internal static string Token(string s)=>s.Length==0?"∅":s.Replace(" ","·").Replace("\n","↵").Replace("\r","").Replace("\t","⇥");
}

sealed class KeyArcs : PrismPlot {
    JsonElement[] keys=[];
    int query,focus=-1;
    public KeyOrbit Orbit;
    public void ShowOrbit(KeyOrbit value){
        Orbit=value;
        if(Orbit!=null){Orbit.Jump=x=>Jump?.Invoke(x);Orbit.Set(lastSample,lastHead,keys);}
    }
    JsonElement lastSample,lastHead;
    public Action<int> Jump;
    public KeyArcs(){
        Height=190;ClipToBounds=true;Focusable=true;
        AutomationProperties.SetName(this,"Measured attention arcs");
        MouseMove+=(_,e)=>{int i=Index(e.GetPosition(this).X);if(i==focus)return;focus=i;Describe();};
        MouseLeave+=(_,_)=>{focus=-1;InvalidateVisual();};
        MouseLeftButtonDown+=(_,e)=>{Focus();focus=Index(e.GetPosition(this).X);Describe();Activate();};
        KeyDown+=(_,e)=>{
            if(keys.Length<1)return;
            if(e.Key==Key.Enter){Activate();e.Handled=true;return;}
            if(e.Key!=Key.Left&&e.Key!=Key.Right)return;
            focus=focus<0?0:Math.Clamp(focus+(e.Key==Key.Left?-1:1),0,keys.Length-1);
            Describe();e.Handled=true;
        };
    }
    int Index(double x)=>keys.Length==0?-1:Math.Clamp((int)(x*keys.Length/Math.Max(1,W)),0,keys.Length-1);
    void Activate(){if(focus>=0&&focus<keys.Length)Jump?.Invoke((int)keys[focus].N("i"));}
    void Describe(){
        if(focus<0||focus>=keys.Length)return;
        var k=keys[focus];
        ToolTip=$"Position {k.N("i")+1:N0}   {Token(k.S("text"))}   {k.N("weight"):P2}";
        AutomationProperties.SetHelpText(this,ToolTip.ToString());InvalidateVisual();
    }
    public double Set(JsonElement sample,JsonElement head){
        query=(int)sample.N("position");lastSample=sample;lastHead=head;
        keys=head.Items("keys").OrderByDescending(x=>x.N("i")==query?2:x.N("weight"))
            .Take(7).OrderBy(x=>x.N("i")).ToArray();
        Orbit?.Set(sample,head,keys);focus=-1;ToolTip=null;InvalidateVisual();
        return Unit(head.N("total")-keys.Sum(k=>k.N("weight")));
    }
    protected override void OnRender(DrawingContext dc){
        dc.DrawRectangle(Paint(Rail),null,new Rect(0,0,W,H));
        if(keys.Length==0||W<60)return;
        double dx=W/keys.Length,y=H-56,rx=W-dx/2;
        var best=keys.MaxBy(x=>x.N("weight"));
        for(int j=0;j<keys.Length;j++){
            double x=dx*(j+.5);
            for(int i=34;i<y-10;i+=12)Dot(dc,new(x,i),.8,Dim,.21);
        }
        dc.DrawLine(new Pen(Paint(Line),1),new(dx/2,y),new(rx,y));
        for(int j=0;j<keys.Length;j++){
            var k=keys[j];double value=Unit(k.N("weight")),x=dx*(j+.5);
            bool self=k.N("i")==query;
            string c=self?Accent:Jade;
            double lift=26+(y-61)*Math.Pow((rx-x)/W,.67),loop=Math.Min(21,dx*.4);
            var path=new StreamGeometry();
            using(var s=path.Open()){
                s.BeginFigure(new(rx,y),false,false);
                if(self)s.BezierTo(new(rx+loop*1.6,y-50),new(rx-loop*1.6,y-50),new(rx,y),true,false);
                else s.BezierTo(new(rx,y-lift*1.32),new(x,y-lift*1.32),new(x,y),true,false);
            }
            dc.PushOpacity(focus>=0&&j!=focus?.15:Math.Clamp(.38+value*2,0,1));
            dc.DrawGeometry(null,new Pen(Paint(c),.7+9*value),path);dc.Pop();
            Dot(dc,new(x,y),9,c,.11);Dot(dc,new(x,y),self?5:2.3+4*Math.Sqrt(value),c);
            if(self)Dot(dc,new(x,y),1.7,Rail);
            Type(dc,Token(k.S("text")),x,y+19,dx-2,self||k.Equals(best)||j==focus?c:Ink,13);
            Type(dc,$"{100*value:0.#}%",x,y+39,dx-1,j==focus?Ink:Dim,11,true);
        }
        var a=focus>=0&&focus<keys.Length?keys[focus]:best;
        Type(dc,$"#{a.N("i")+1:N0}   {Token(a.S("text"))}    {a.N("weight"):P2}",W/2,16,W-20,a.N("i")==query?Accent:Jade,12,true);
    }
}

sealed class MassRiver : PrismPlot {
    internal static readonly string[] Colors={"#555662","#9D99F0","#74E0BB","#6899ED","#F3C06D","#F190C0","#58C3D3","#F47F52"};
    internal static readonly string[] Names={"Unmapped","System","User","History","Memory","Tools","Files","Reply"};
    JsonElement[] samples=[];
    int selection,head;
    public Action<int> Jump;
    public MassRiver(){
        Height=48;ClipToBounds=true;
        MouseLeftButtonDown+=(_,e)=>{if(samples.Length>0)Jump?.Invoke(Math.Clamp((int)(e.GetPosition(this).X*samples.Length/Math.Max(1,W)),0,samples.Length-1));};
    }
    public void Set(JsonElement[] rows,int i,int h){samples=rows;selection=i;head=h;InvalidateVisual();}
    protected override void OnRender(DrawingContext dc){
        if(W<=1||samples.Length==0)return;
        dc.DrawRectangle(Paint(Card),null,new Rect(0,0,W,H));
        var n=samples.Length;
        double width=W/n;
        for(int i=0;i<n;i++){
            var data=samples[i].At("attention").Items("heads").ElementAtOrDefault(head);
            if(data.ValueKind!=JsonValueKind.Object)continue;
            double p=Unit(data.N("prompt")),g=Unit(data.N("generated"));
            double x=i*width;
            var bands=data.Items("sources");
            if(bands.Length==8){
                double y=0;
                for(int j=0;j<8;j++){
                    double dh=H*Unit(bands[j].GetDouble());
                    dc.DrawRectangle(Paint(Colors[j]),null,new Rect(x,y,width+.1,dh));y+=dh;
                }
                continue;
            }
            dc.DrawRectangle(Paint("#508F7C"),null,new Rect(x,0,width+.1,H*p));
            dc.DrawRectangle(Paint("#C06343"),null,new Rect(x,H*p,width+.1,H*g));
        }
        double at=(selection+.5)*width;
        dc.DrawLine(new Pen(Paint(Ink),2),new(at,0),new(at,H));
    }
}

// Rings are latest observed selections per instrumented layer up to the scrub point.
sealed class Constellation : PrismPlot {
    readonly SortedDictionary<int,(int width,int[] ids)> layers=new();
    int active,hover=-1;
    double Radius=>Math.Min(W,H)/2-12;
    public Action<string> Readout;
    public Constellation(){
        Height=270;ClipToBounds=true;Focusable=true;
        AutomationProperties.SetName(this,"Selected experts by layer");
        MouseMove+=(_,e)=>{
            if(layers.Count<1||Radius<=38)return;
            double r=(e.GetPosition(this)-new Point(W/2,H/2)).Length;
            int i=(int)Math.Round((r-38)/(Radius-38)*layers.Count)-1;
            SelectLayer(i<0||i>=layers.Count?-1:layers.Keys.ElementAt(i));
        };
        MouseLeave+=(_,_)=>SelectLayer(-1);
        MouseLeftButtonDown+=(_,_)=>Focus();
        KeyDown+=(_,e)=>{
            if(layers.Count==0||e.Key!=Key.Up&&e.Key!=Key.Down)return;
            int i=Array.IndexOf(layers.Keys.ToArray(),hover<0?active:hover);
            SelectLayer(layers.Keys.ElementAt(Math.Clamp(i+(e.Key==Key.Up?1:-1),0,layers.Count-1)));
            e.Handled=true;
        };
    }
    void SelectLayer(int layer){
        if(layer==hover)return;
        hover=layer;
        Describe();InvalidateVisual();
    }
    void Describe(){
        int layer=hover<0?active:hover;
        var summary=layers.TryGetValue(layer,out var group)?"L"+layer+"    /    "+string.Join("  ",group.ids):"";
        AutomationProperties.SetHelpText(this,summary);
        Readout?.Invoke(summary);
        if(Readout==null)ToolTip=summary;
    }
    public void Snapshot(JsonElement a){
        var events=a.Items("routes");
        Set(events,events.Length-1,true,0);
        int l=(int)a.N("layer");
        if(layers.ContainsKey(l))active=l;
        Describe();
    }
    public void Set(JsonElement[] events,int index,bool paired,int width){
        layers.Clear();active=hover=-1;
        for(int i=0;i<=index&&i<events.Length&&i<128;i++){
            var r=events[i];
            active=paired?(int)r.N("layer"):r[0].GetInt32();
            var ids=paired?r.Items("actual"):r[1].EnumerateArray().ToArray();
            if(ids.Length>64||ids.Any(a=>a.ValueKind!=JsonValueKind.Number||!a.TryGetInt32(out _)))continue;
            layers[active]=(Math.Clamp(paired?(int)r.N("width"):width,1,1024),ids.Select(a=>a.GetInt32()).ToArray());
        }
        Describe();InvalidateVisual();
    }
    protected override void OnRender(DrawingContext dc){
        dc.DrawRectangle(Brushes.Transparent,null,new Rect(RenderSize));
        double max=Radius;
        int mark=hover<0?active:hover;
        if(max<20)return;
        int k=0;
        Point center=new(W/2,H/2);
        foreach(var (layer,group) in layers){
            double r=38+(max-38)*++k/layers.Count;
            bool dense=layers.Count>20;
            bool on=layer==mark;
            if(!dense||on||k%8==0)
                dc.DrawEllipse(null,new Pen(Paint(on?"#9D563B":Line),on?1.2:.7),center,r,r);
            for(int i=0;i<group.width;i++){
                double angle=i*Math.Tau/group.width;
                var pt=center+new Vector(Math.Sin(angle)*r,-Math.Cos(angle)*r);
                if(!group.ids.Contains(i)){
                    dc.DrawEllipse(Paint(dense?"#373839":"#595B60"),null,pt,dense?.54:.72,dense?.54:.72);
                    continue;
                }
                var color=on?Accent:Jade;
                if(on||!dense)Dot(dc,pt,4.3,color,.18);
                dc.DrawEllipse(Paint(color),null,pt,on?2.7:dense?1.25:1.7,on?2.7:dense?1.25:1.7);
            }
        }
        Type(dc,mark<0?"—":"L"+mark,W/2,H/2-7,70,Accent,19,true);
        Type(dc,layers.Count+" rings",W/2,H/2+13,72,Dim,11,true);
    }
}

