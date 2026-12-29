namespace Aperture;

// Each instrument is drawn on one surface. Pointer and keyboard share a cursor.
sealed class HeadAtlas : PrismPlot {
    readonly JsonElement[] rows;
    readonly JsonElement[][] scores;
    readonly int columns;
    int x,y;
    public Action<int,int> Inspect;
    public Action<string> Hint;
    public HeadAtlas(JsonElement[] atlas){
        rows=atlas; scores=rows.Select(r=>r.Items("scores")).ToArray();
        columns=scores.Max(s=>s.Length);
        Height=Math.Clamp(6*rows.Length+28,144,360);Focusable=true;
        AutomationProperties.SetName(this,"Head concentration. Use arrow keys and Enter to inspect.");
        MouseMove+=(_,e)=>{var p=e.GetPosition(this);Select((int)((p.X-34)*columns/Math.Max(1,W-38)),(int)((p.Y-16)*rows.Length/(H-20)));};
        MouseLeftButtonDown+=(_,_)=>{Focus();Activate();};
        KeyDown+=(_,e)=>{
            if(e.Key==Key.Enter)Activate();
            else if(e.Key is Key.Up or Key.Down or Key.Left or Key.Right)
                Select(x+(e.Key==Key.Left?-1:e.Key==Key.Right?1:0),y+(e.Key==Key.Up?-1:e.Key==Key.Down?1:0));
            else return;
            e.Handled=true;
        };
    }
    public Action<int,int> MoveCursor;
    public void Activate(){if(scores[y][x].ValueKind==JsonValueKind.Number)Inspect?.Invoke((int)rows[y].N("layer"),x);}
    public void Select(int h,int layer){
        y=Math.Clamp(layer,0,rows.Length-1);x=Math.Clamp(h,0,scores[y].Length-1);
        MoveCursor?.Invoke(x,y);
        var v=scores[y][x];
        Hint?.Invoke($"Layer {rows[y].N("layer")}    /    Head {x}    ·    "+(v.ValueKind==JsonValueKind.Number?$"{v.GetDouble():P1} concentrated":"Unavailable"));
        InvalidateVisual();
    }
    protected override void OnRender(DrawingContext dc){
        if(W<55||columns==0)return;
        dc.DrawRectangle(Paint(Rail),null,new(0,0,W,H));
        double dx=(W-38)/columns,dy=(H-20)/rows.Length;
        for(int i=0;i<columns;i+=Math.Max(1,columns/6))Type(dc,"H"+i,34+(i+.5)*dx,7,40,Sub,10,true);
        for(int j=0;j<rows.Length;j++){
            if(j%Math.Max(1,(int)Math.Ceiling(18/dy))==0)Type(dc,"L"+rows[j].N("layer"),15,16+(j+.5)*dy,30,Sub,10,true);
            for(int i=0;i<scores[j].Length;i++){
                var v=scores[j][i];if(v.ValueKind!=JsonValueKind.Number)continue;
                double val=Unit(v.GetDouble());
                var r=new Rect(34+i*dx,16+j*dy,Math.Max(.5,dx-1),Math.Max(.5,dy-1));
                dc.PushOpacity(.15+.85*val);
                dc.DrawRoundedRectangle(Paint(val>.85?Gold:Jade),null,r,1.3,1.3);dc.Pop();
                if(i==x&&j==y)dc.DrawRectangle(null,new Pen(Paint(Ink),1.5),r);
            }
        }
    }
}
sealed class CacheOrbit : PrismPlot {
    readonly JsonElement[] data;
    readonly int[] layers;
    readonly string[] colors={Jade,Accent,"#7CAFF4"};
    int at;
    public Action<int> Pick;
    public CacheOrbit(JsonElement[] events){
        data=events;
        layers=data.Select(e=>(int)e.N("layer")).Distinct().Order().ToArray();
        Height=345;Focusable=true;ClipToBounds=true;
        AutomationProperties.SetName(this,"Expert cache dispatches. Arrow keys scrub, Home and End jump.");
        MouseLeftButtonDown+=(_,e)=>{
            Focus();var pt=e.GetPosition(this);
            if(pt.Y>=H-82)Pick?.Invoke(Math.Clamp((int)(pt.X*data.Length/Math.Max(1,W)),0,data.Length-1));
            else{
                var r=(pt-new Point(W/2,129)).Length;
                int layer=layers.MinBy(k=>Math.Abs(Radius(k)-r));
                Pick?.Invoke(Enumerable.Range(0,data.Length).Where(i=>data[i].N("layer")==layer).MinBy(i=>Math.Abs(i-at)));
            }
        };
        KeyDown+=(_,e)=>{
            int v=e.Key switch {Key.Left=>at-1,Key.Right=>at+1,Key.Home=>0,Key.End=>data.Length-1,_=>-1};
            if(v<0)return;Pick?.Invoke(Math.Min(data.Length-1,v));e.Handled=true;
        };
    }
    public void Set(int i){at=i;InvalidateVisual();}
    double Radius(int layer)=>60+61.0*(1+Array.IndexOf(layers,layer))/layers.Length;
    protected override void OnRender(DrawingContext dc){
        if(W<120)return;
        dc.DrawRectangle(Paint(Rail),null,new Rect(0,0,W,H));
        var center=new Point(W/2,129);var current=data[at];
        var seen=new HashSet<int>();
        for(int i=at;i>=0&&seen.Count<layers.Length;i--){
            var r=data[i];int l=(int)r.N("layer");
            if(!seen.Add(l))continue;
            double radius=Radius(l),n=r.N("width");
            if(n<1||n>1024)continue;
            dc.DrawEllipse(null,new Pen(Paint(i==at?"#82604B":"#353539"),1),center,radius,radius);
            if(i==at)for(int k=0;k<n;k++)Dot(dc,PointFor(k),.95,"#AA8673",.55);
            Point PointFor(int id){
                double a=2*Math.PI*id/n-Math.PI/2;
                return new(center.X+radius*Math.Cos(a),center.Y+radius*Math.Sin(a));
            }
            foreach(var state in r.Items("states")){
                var p=PointFor(state[0].GetInt32());var color=colors[state[1].GetInt32()];
                if(i==at){Dot(dc,p,7,color,.18);Dot(dc,p,3.1,color);}
                else Dot(dc,p,2.1,color,.68);
            }
        }
        Type(dc,"LAYER",W/2,104,100,Sub,10,true);Type(dc,current.N("layer").ToString(),W/2,129,100,Ink,27,true);
        Type(dc,$"#{at+1:N0}",W/2,155,100,Gold,11,true);
        double ms(JsonElement e)=>e.N("wait")+e.N("plan")+e.N("submit");
        // Aggregate to the maximum in each pixel column so narrow stalls survive.
        int bins=Math.Min(data.Length,(int)W);
        double max=Math.Max(1,data.Max(ms)),dx=W/bins;
        for(int j=0;j<bins;j++){
            int p=j*data.Length/bins,end=(j+1)*data.Length/bins;
            for(int k=p+1;k<end;k++)if(ms(data[k])>ms(data[p]))p=k;
            var ev=data[p];double bottom=H-5;
            void Segment(double us,string color){
                double size=68*us/max;bottom-=size;
                dc.DrawRectangle(Paint(color),null,new(j*dx,bottom,Math.Max(1,dx-.5),size));
            }
            Segment(ev.N("wait"),"#76BFA8");Segment(ev.N("plan"),Gold);Segment(ev.N("submit"),Accent);
        }
        double cursor=W*(at+.5)/data.Length;
        dc.DrawLine(new Pen(Paint(Ink),1.5),new(cursor,H-78),new(cursor,H-4));
    }
}