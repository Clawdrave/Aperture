namespace Aperture;

// One immutable score per decoder record. Draw at most a screenful of columns.
sealed class TraceRibbon : FrameworkElement {
    readonly double[] uncertainty;
    readonly double[] probabilities;
    readonly Action<int> select;
    readonly TextBlock legend;
    int chosen=-1,hover=-1;
    public int Peak {get;}
    public static double Floor(JsonElement record){
        double sum=0,bits=0;
        foreach(var item in record.Items("top")){
            if(item.At("logprob").ValueKind!=JsonValueKind.Number)continue;
            var p=Math.Exp(item.N("logprob"));
            if(!(p>0&&p<=1))continue;
            sum+=p;bits-=p*Math.Log2(p);
        }
        if(sum<=0||sum>1.001)return -1;
        double tail=1-sum;
        return bits+(tail>0?-tail*Math.Log2(tail):0);
    }
    public TraceRibbon(JsonElement[] rows,TextBlock readout,Action<int> jump){
        legend=readout; select=jump;
        Height=64;Cursor=Cursors.Cross;ClipToBounds=true;
        AutomationProperties.SetName(this,"Token uncertainty over the recorded reply");
        uncertainty=rows.Select(Floor).ToArray();
        probabilities=rows.Select(r=>r.At("logprob").ValueKind==JsonValueKind.Number?Math.Exp(r.N("logprob")):-1d).ToArray();
        Peak=Array.IndexOf(uncertainty,uncertainty.Max());
        MouseMove+=(_,e)=>{hover=Index(e.GetPosition(this).X);if(IsMouseCaptured)select(hover);Update();};
        MouseLeave+=(_,_)=>{hover=-1;Update();};
        MouseLeftButtonDown+=(_,e)=>{CaptureMouse();select(Index(e.GetPosition(this).X));e.Handled=true;};
        MouseLeftButtonUp+=(_,e)=>{ReleaseMouseCapture();e.Handled=true;};
    }
    int Index(double x)=>Math.Clamp((int)(x*uncertainty.Length/Math.Max(1,ActualWidth)),0,uncertainty.Length-1);
    public void FocusScore(int i){chosen=i;Update();}
    void Update(){
        int i=hover>=0?hover:chosen;
        if(i>=0){
            var bits=uncertainty[i]>=0?$"{uncertainty[i]:0.00} bits":"unscored";
            var p=probabilities[i]>=0?$"{probabilities[i]:P1}":"—";
            legend.Text=$"#{i+1:N0}    {bits}    ·    picked {p}";
        }
        InvalidateVisual();
    }
    protected override void OnRender(DrawingContext dc){
        double h=ActualHeight,w=ActualWidth;
        if(w<2||h<8)return;
        dc.DrawRoundedRectangle(Paint("#141416"),null,new Rect(0,0,w,h),6,6);
        int n=uncertainty.Length,bins=Math.Min(n,Math.Max(1,(int)(w/3)));
        double step=w/bins,scale=(h-14)/Math.Log2(6);
        var pen=new Pen(Paint("#2E2E34"),1);
        for(int i=1;i<=2;i++)dc.DrawLine(pen,new(0,h-10-i*scale),new(w,h-10-i*scale));
        for(int j=0;j<bins;j++){
            int start=j*n/bins,end=(j+1)*n/bins;
            double bits=-1,p=2;
            for(int k=start;k<end;k++){
                bits=Math.Max(bits,uncertainty[k]);
                if(probabilities[k]>=0)p=Math.Min(p,probabilities[k]);
            }
            double x=j*step+0.5,width=Math.Max(1,step-1);
            if(bits>=0){
                double bar=Math.Clamp(bits*scale,1,h-12);
                dc.DrawRoundedRectangle(Paint(bits>=1.5?Accent:bits>=.65?Gold:"#7386A8"),null,new Rect(x,h-10-bar,width,bar),1,1);
            }
            dc.DrawRectangle(Paint(p>1?"#36363C":p>=.8?Jade:p>=.3?Gold:"#FF9985"),null,new Rect(x,h-6,width,3));
        }
        void Mark(int i,string color){
            if(i<0)return;
            double x=(i+.5)*w/n;
            dc.DrawLine(new Pen(Paint(color),1),new(x,2),new(x,h-2));
        }
        Mark(chosen,Ink);Mark(hover,"#90FFFFFF");
    }
}

