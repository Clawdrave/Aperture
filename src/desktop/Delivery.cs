namespace Aperture;

// A single turn, counted at the UI event boundary. Rebin long turns in place.
sealed class Delivery {
    public const int Size=64;
    public readonly int[] Reason=new int[Size],Text=new int[Size];
    public int Millis {get;private set;}=200;
    public int Used {get;private set;}
    public long Elapsed {get;private set;}
    public void Clear(){
        Millis=200;Used=0;Elapsed=0;Array.Clear(Reason);Array.Clear(Text);
    }
    public void Advance(long ms){
        Elapsed=ms;
        while(ms/Millis>=Size){
            foreach(var a in new[]{Reason,Text}){
                for(int i=0;i<Size/2;i++)a[i]=a[2*i]+a[2*i+1];
                Array.Clear(a,Size/2,Size/2);
            }
            Millis*=2;
        }
        Used=1+(int)(ms/Millis);
    }
    public void Push(long ms,bool reasoning){
        Advance(ms);
        (reasoning?Reason:Text)[Used-1]++;
    }
}

sealed class DeliveryPlot : FrameworkElement {
    readonly Delivery data;
    readonly TextBlock readout;
    int hover=-1;
    static readonly Pen grid=new(Paint("#343439"),1);
    public DeliveryPlot(Delivery source,TextBlock label){
        data=source;readout=label;Height=66;Cursor=Cursors.Cross;
        MouseLeave+=(_,_)=>{hover=-1;Refresh();};
        MouseMove+=(_,args)=>{
            hover=Math.Clamp((int)(args.GetPosition(this).X/Math.Max(1,ActualWidth)*Delivery.Size),0,Delivery.Size-1);
            Refresh();
        };
        Refresh();
    }
    public void Refresh(){
        int i=hover;
        readout.Text=i>=0&&i<data.Used
            ?$"{i*data.Millis/1000d:0.0} s   ·   {data.Reason[i]} reasoning   /   {data.Text[i]} reply"
            :data.Used>0?$"{data.Elapsed/1000d:0.0} s   ·   {data.Millis/1000d:0.0} s per bar   ·   hover to inspect":"Waiting for the next message";
        InvalidateVisual();
    }
    protected override void OnRender(DrawingContext dc){
        double w=ActualWidth/Delivery.Size,h=ActualHeight-3;
        if(w<=0||h<=0)return;
        dc.DrawRectangle(Brushes.Transparent,null,new Rect(RenderSize));
        for(int j=0;j<=3;j++)dc.DrawLine(grid,new(0,h*j/3+1),new(ActualWidth,h*j/3+1));
        int peak=1;
        for(int i=0;i<data.Used;i++)peak=Math.Max(peak,data.Reason[i]+data.Text[i]);
        for(int i=0;i<data.Used;i++){
            double x=i*w,y=h+1;
            if(hover==i)dc.DrawRectangle(Paint("#25FFFFFF"),null,new Rect(x,0,w,ActualHeight));
            void Part(int n,string color){
                if(n==0)return;
                double size=n*h/peak;
                y-=size;
                dc.DrawRoundedRectangle(Paint(i==hover?Ink:color),null,new Rect(x+.35,y,Math.Max(.5,w-1.2),size),.8,.8);
            }
            Part(data.Reason[i],Jade);Part(data.Text[i],Accent);
        }
    }
}

partial class Shell {
    readonly Delivery delivery=new();
    DeliveryPlot plot;
    void ResetFlow(){delivery.Clear();plot?.Refresh();}
    void RecordFlow(string chunk,bool thinking){
        if(chunk.Length>0)delivery.Push(watch.ElapsedMilliseconds,thinking);
    }
    void UpdatePlot(){
        if(plot?.IsVisible!=true||!busy||!watch.IsRunning)return;
        delivery.Advance(watch.ElapsedMilliseconds);plot.Refresh();
    }
    void FlowPanel(){
        var label=Txt("",11,Dim,false,Mono);
        plot=new DeliveryPlot(delivery,label);
        Add(Layer(Txt("STREAM EVENTS",11,Sub,false,Mono).Place(UI.Left),
                  Row(Txt("●  Reasoning",11,Jade),Txt("●  Reply",11,Accent).Space(10)).Place(Right)),
            plot.Space(0,10,0,5),label.Space(0,0,0,15));
    }
}

