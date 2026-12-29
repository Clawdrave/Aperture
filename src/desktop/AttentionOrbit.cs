namespace Aperture;

// Angles encode order within the displayed subset. Never normalize missing keys away.
sealed class KeyOrbit : PrismPlot {
    JsonElement[] keys=[];
    int position,focus;
    string query="";
    double omitted,sink;
    public Action<int> Jump;
    public KeyOrbit(){
        Height=312;Focusable=true;ClipToBounds=true;
        AutomationProperties.SetName(this,"Attention orbit. Left or right selects a key. Enter visits its query.");
        MouseMove+=(_,e)=>PointAt(e.GetPosition(this),false);
        MouseLeftButtonDown+=(_,e)=>{Focus();PointAt(e.GetPosition(this),true);};
        KeyDown+=(_,e)=>{
            if(keys.Length==0)return;
            if(e.Key==Key.Enter)Jump?.Invoke((int)keys[focus].N("i"));
            else if(e.Key==Key.Left||e.Key==Key.Right)Select((focus+keys.Length+(e.Key==Key.Left?-1:1))%keys.Length);
            else return;
            e.Handled=true;
        };
    }
    Point CenterPoint=>new(W/2,(H-25)/2);
    double Radius=>Math.Max(30,Math.Min(W*.33,(H-25)*.344));
    static Vector Ray(double a)=>new(Math.Sin(a),-Math.Cos(a));
    double Angle(int j)=>2*Math.PI*j/keys.Length;
    void PointAt(Point p,bool activate){
        if(keys.Length==0)return;
        var v=p-CenterPoint;
        if(v.Length<Radius*.58)return;
        int n=(int)Math.Round(Math.Atan2(v.X,-v.Y)*keys.Length/(2*Math.PI));
        var target=(n+keys.Length)%keys.Length;
        if(target!=focus)Select(target);
        if(activate)Jump?.Invoke((int)keys[focus].N("i"));
    }
    void Select(int n){
        if(keys.Length==0)return;
        focus=n;
        var k=keys[focus];
        string desc=$"#{k.N("i")+1:N0}   {Token(k.S("text"))}    {k.N("weight"):P2}";
        ToolTip=desc;AutomationProperties.SetHelpText(this,desc);InvalidateVisual();
    }
    public void Set(JsonElement a,JsonElement h,JsonElement[] visible){
        keys=visible;position=(int)a.N("position");query=Token(a.S("query"));
        omitted=Unit(h.N("total")-keys.Sum(k=>k.N("weight")));sink=Unit(h.N("sink"));
        if(keys.Length>0)Select(Enumerable.Range(0,keys.Length).MaxBy(i=>keys[i].N("weight")));
        else {ToolTip=null;InvalidateVisual();}
    }
    protected override void OnRender(DrawingContext dc){
        dc.DrawRectangle(Paint(Rail),null,new(0,0,W,H));
        if(keys.Length==0||W<140)return;
        var center=CenterPoint;double r=Radius;
        for(int j=0;j<96;j++){
            var ray=Ray(j*Math.PI/48);
            dc.DrawLine(new Pen(Paint(j%8==0?Sub:Line),1),center+ray*(r-8),center+ray*(r-(j%8==0?14:10)));
        }
        for(int j=0;j<keys.Length;j++){
            var k=keys[j];var angle=Angle(j);var dir=Ray(angle);bool self=k.N("i")==position;
            double weight=Unit(k.N("weight"));
            var tint=self?Accent:Jade;
            var end=center+dir*r;
            var path=new StreamGeometry();
            using(var ctx=path.Open()){
                ctx.BeginFigure(center+Ray(angle-.8)*30,false,false);
                ctx.BezierTo(center+Ray(angle-.84)*r*.63,center+Ray(angle-.1)*r*.56,end,true,false);
            }
            var pen=new Pen(Paint(tint),.75+weight*13);
            if(j==focus){
                dc.PushOpacity(.14);dc.DrawGeometry(null,new Pen(Paint(tint),5+weight*13),path);dc.Pop();
                Dot(dc,end,14,tint,.09);
            }
            dc.PushOpacity(j==focus?1:.34+weight*.6);dc.DrawGeometry(null,pen,path);dc.Pop();
            Dot(dc,end,3+6*Math.Sqrt(weight),tint);
            if(j==focus)dc.DrawEllipse(null,new Pen(Paint(Ink),1.2),end,10,10);
            var label=center+dir*(r+25);
            if(Math.Abs(dir.X)>.65)label.X+=Math.Sign(dir.X)*Math.Min(32,Math.Max(0,W/2-r-56));
            double cap=Math.Max(9,Math.Min(Math.Abs(dir.X)>.65?Math.Max(26,2*(Math.Abs(label.X-center.X)-r-12)):88,2*Math.Min(label.X,W-label.X)-3));
            Type(dc,Token(k.S("text")),label.X,label.Y-6,cap,j==focus?tint:Ink,12,true);
            Type(dc,$"{100*weight:0.#}%",label.X,label.Y+9,cap,j==focus?Ink:Dim,11,true);
        }
        Dot(dc,center,39,Rail);Dot(dc,center,34,Ground);
        double phase=0;
        void Band(double fraction,string tint){
            if(fraction<=0)return;
            double start=phase;phase+=fraction*Math.PI*2;
            var p=new StreamGeometry();
            using(var ctx=p.Open()){
                ctx.BeginFigure(center+Ray(start)*35,false,false);
                ctx.ArcTo(center+Ray(Math.Min(phase,start+Math.PI*2-.00001))*35,new Size(35,35),0,fraction>.5,SweepDirection.Clockwise,true,false);
            }
            dc.DrawGeometry(null,new Pen(Paint(tint),3.2),p);
        }
        Band(Unit(keys.Sum(k=>k.N("weight"))),Jade);Band(omitted,"#666775");Band(sink,Gold);
        Type(dc,query,center.X,center.Y-6,60,Ink,13,true);
        Type(dc,$"#{position+1}",center.X,center.Y+10,56,Dim,10,true);
        var item=keys[focus];int source=(int)item.N("source",-1);
        var origin=source>=0&&source<8?MassRiver.Names[source]:"Key";
        Type(dc,$"{origin}  #{item.N("i")+1:N0}   {Token(item.S("text"))}    {item.N("weight"):P2}",W/2,H-13,W-10,Ink,12,true);
    }
}

// Radius follows recorded layer order. Clockwise angle is the head index.
sealed class LayerRings : PrismPlot {
    readonly JsonElement[] rows;
    readonly JsonElement[][] values;
    public Action<int,int> SelectCell;
    public Action Activate;
    int h,l;
    Point Origin=>new(W/2,H/2);
    double Outer=>Math.Min(W,H)*.47;
    double Pitch=>(Outer-38)/rows.Length;
    public LayerRings(JsonElement[] data){
        rows=data;values=data.Select(v=>v.Items("scores")).ToArray();
        Focusable=true;ClipToBounds=true;Height=340;
        AutomationProperties.SetName(this,"Attention concentration rings. Up and down choose layer. Left and right choose head.");
        MouseMove+=(_,e)=>Pick(e.GetPosition(this),false);
        MouseLeftButtonDown+=(_,e)=>{Focus();Pick(e.GetPosition(this),true);};
        KeyDown+=(_,e)=>{
            if(e.Key==Key.Enter)Activate?.Invoke();
            else if(e.Key is Key.Left or Key.Right or Key.Up or Key.Down)
                SelectCell?.Invoke(h+(e.Key==Key.Left?-1:e.Key==Key.Right?1:0),l+(e.Key==Key.Up?-1:e.Key==Key.Down?1:0));
            else return;
            e.Handled=true;
        };
    }
    void Pick(Point p,bool open){
        var d=p-Origin;
        if(d.Length<38||d.Length>=Outer)return;
        int y=Math.Clamp((int)((d.Length-38)/Pitch),0,rows.Length-1),count=values[y].Length;
        int x=((int)Math.Round(Math.Atan2(d.X,-d.Y)*count/(2*Math.PI))+count)%count;
        SelectCell?.Invoke(x,y);
        if(open)Activate?.Invoke();
    }
    public void Select(int x,int y){
        h=x;l=y;InvalidateVisual();
        AutomationProperties.SetHelpText(this,$"Layer {rows[l].N("layer")}, head {h}, {ValueText()}");
    }
    string ValueText()=>values[l][h].ValueKind==JsonValueKind.Number?$"{values[l][h].GetDouble():P1}":"—";
    protected override void OnRender(DrawingContext dc){
        dc.DrawRectangle(Paint(Rail),null,new(0,0,W,H));
        if(Pitch<=0)return;
        Point chosen=Origin;
        for(int j=0;j<rows.Length;j++){
            double r=38+(j+.5)*Pitch;
            dc.DrawEllipse(null,new Pen(Paint(j==l?Sub:Line),j==l?1:.65),Origin,r,r);
            for(int i=0;i<values[j].Length;i++){
                var val=values[j][i];
                double angle=Math.Tau*i/values[j].Length;
                var p=Origin+new Vector(Math.Sin(angle),-Math.Cos(angle))*r;
                if(i==h&&j==l)chosen=p;
                if(val.ValueKind!=JsonValueKind.Number)continue;
                double score=Unit(val.GetDouble());
                Dot(dc,p,Math.Max(.45,Math.Min(Math.Min(3.6,Pitch*.43),r*2.7/values[j].Length)),score>.85?Gold:Jade,.12+.88*score);
            }
        }
        dc.DrawEllipse(null,new Pen(Paint(Ink),1.4),chosen,5.2,5.2);
        Type(dc,$"L{rows[l].N("layer")} H{h}",W/2,H/2-8,72,Dim,11,true);
        Type(dc,ValueText(),W/2,H/2+9,72,Ink,14,true);
    }
}