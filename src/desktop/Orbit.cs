using System.Globalization;
namespace Aperture;

// Render directly into one WPF visual. No per-frame controls or global rendering subscription.
sealed class Orbit : FrameworkElement {
    readonly DispatcherTimer timer;
    readonly Stopwatch age=new();
    int[] ids=[],guesses=[];
    bool paired;
    static readonly Pen miss=new(Paint(Gold),1.7);
    int count=128;
    int? layer;
    double[] energies=[];
    double phase;
    bool frozen;
    static readonly Pen faint=new(Paint("#342F31"),1);
    static readonly Pen guide=new(Paint("#4B403B"),1);
    static readonly Pen path=new(Paint("#A55A41"),1.2);
    static readonly Pen coolPath=new(Paint("#477F70"),1.1);
    static readonly Typeface face=new(new FontFamily(Mono),FontStyles.Normal,FontWeights.Regular,FontStretches.Normal);
    public Orbit(){
        Height=282;
        timer=Clock(42,()=>{if(!frozen&&(layer==null||age.ElapsedMilliseconds<1050)){phase+=.016;InvalidateVisual();}});
        timer.Stop();
        Loaded+=(_,_)=>timer.Start();
        Unloaded+=(_,_)=>timer.Stop();
        IsVisibleChanged+=(_,_)=>{if(IsVisible)timer.Start();else timer.Stop();};
    }
    public void Set(int? number,int experts,int[] last,double[] energy,bool pause,int[] predicted=null){
        paired=predicted!=null;guesses=predicted??[];
        if(!ids.SequenceEqual(last)||number!=layer)age.Restart();
        ids=last;count=Math.Clamp(experts,1,1024);energies=energy;layer=number;frozen=pause;
        InvalidateVisual();
    }
    protected override void OnRender(DrawingContext dc){
        var center=new Point(ActualWidth*.5,ActualHeight*.5);
        double radius=Math.Min(ActualHeight,ActualWidth)*.435;
        if(radius<12)return;
        Point At(double a,double r)=>center+new Vector(Math.Sin(a)*radius*r,-Math.Cos(a)*radius*r);
        void Caption(string s,int dy,double size,string color){
            var f=new FormattedText(s,CultureInfo.InvariantCulture,FlowDirection.LeftToRight,face,size,Paint(color),VisualTreeHelper.GetDpi(this).PixelsPerDip);
            dc.DrawText(f,new Point(center.X-f.Width/2,center.Y+dy-f.Height/2));
        }
        var sim=layer==null;
        int n=sim?12:count;
        double step=Math.Tau/n;
        foreach(var f in new[]{.38,.65,.93,1.055})dc.DrawEllipse(null,faint,center,radius*f,radius*f);
        for(int i=0;i<n;i++){
            double a=step*i;
            bool lit=sim||ids.Contains(i);
            double h=sim&&energies.Length>i?Math.Clamp((energies[i]-.13)*10,0,1):0;
            dc.DrawLine(lit?path:guide,At(a,.968),At(a,sim?1+h*.085:i%8==0?1.04:1.005));
            bool guessed=paired&&guesses.Contains(i);
            if(guessed){
                var pin=At(a,1.064);
                dc.DrawEllipse(lit?Paint(Jade):null,lit?coolPath:miss,pin,4,4);
                dc.DrawLine(lit?coolPath:miss,At(a,.94),At(a,1.026));
            }
            if(!lit)continue;
            int order=sim?i:Array.IndexOf(ids,i);
            bool accent=sim?i%3!=0:paired?!guessed:order<4;
            var color=accent?Accent:Jade;
            Point p=At(a,.925),q=At(a+.78,.39),b=At(a+.2,.59);
            var curve=new StreamGeometry();
            using(var ctx=curve.Open()){
                ctx.BeginFigure(p,false,false);
                ctx.QuadraticBezierTo(b,q,true,false);
            }
            curve.Freeze();
            dc.DrawGeometry(null,accent?path:coolPath,curve);
            dc.DrawEllipse(Paint(color),null,q,2,2);
            double s=sim?2+3*h:3;
            dc.DrawEllipse(Paint(color),null,p,s,s);
            if(!frozen&&(sim||age.ElapsedMilliseconds<1000)){
                double t=(phase*(sim?.6+h:2)+.213*order)%1;
                Point dot=p+(b-p)*(2*t*(1-t))+(q-p)*(t*t);
                dc.DrawEllipse(Paint(accent?"#48FF9664":"#405FE4C2"),null,dot,6,6);
                dc.DrawEllipse(Paint(accent?"#FFD4A1":"#7FE6C7"),null,dot,2.3,2.3);
            }
        }
        dc.DrawEllipse(Paint("#211E20"),guide,center,radius*.32,radius*.32);
        Caption(sim?"12":layer.Value.ToString("00"),-6,25,Ink);
        Caption(sim?"VESSELS":"LAYER",14,10,Gold);
    }
}

// Two cells per dispatch, one per candidate. Store the exact snapshot that the
// user clicks even if more telemetry arrives while the field is frozen.
sealed class PredictionStrip : FrameworkElement {
    JsonElement snapshot;
    JsonElement[] rows=[];
    readonly Action<JsonElement,int> pick;
    int active=-1,hover=-1;
    static readonly Pen marker=new(Paint(Ink),1.1);
    public PredictionStrip(Action<JsonElement,int> select){
        pick=select;Height=28;Cursor=Cursors.Hand;
        AutomationProperties.SetName(this,"Recent forecast history");
        MouseMove+=(_,e)=>{
            hover=At(e.GetPosition(this).X);
            if(hover<0)ToolTip=null;
            else{
                var row=rows[hover];
                ToolTip=$"Call {row.N("step"):N0}   /   layer {row.N("layer")}\n"+
                    "Guess   "+string.Join("  ",row.Items("guess"))+"\n"+
                    "Router   "+string.Join("  ",row.Items("actual"));
            }
            InvalidateVisual();
        };
        MouseLeave+=(_,_)=>{hover=-1;InvalidateVisual();};
        MouseLeftButtonDown+=(_,e)=>{
            int i=At(e.GetPosition(this).X);
            if(i>=0)pick(snapshot,i);
        };
    }
    int At(double x){
        int i=(int)(x*32/Math.Max(1,ActualWidth))+rows.Length-32;
        return i>=0&&i<rows.Length?i:-1;
    }
    public void Set(JsonElement s,JsonElement[] data,int index){
        snapshot=s;rows=data;active=index;InvalidateVisual();
    }
    protected override void OnRender(DrawingContext dc){
        double w=ActualWidth/32;
        if(w<2)return;
        dc.DrawRectangle(Brushes.Transparent,null,new Rect(RenderSize));
        for(int i=0;i<32;i++){
            int j=i+rows.Length-32;
            double x=i*w;
            var guesses=j<0?[]:rows[j].Items("guess");
            var actual=j<0?[]:rows[j].Items("actual");
            for(int n=0;n<2;n++){
                var brush=n<guesses.Length?Paint(actual.Any(id=>id.GetInt32()==guesses[n].GetInt32())?Jade:"#9E6944"):Paint(Line);
                dc.DrawRoundedRectangle(brush,null,new Rect(x+1.2,4+n*11,w-2,9),1.3,1.3);
            }
            if(j>=0&&(j==active||j==hover))
                dc.DrawRoundedRectangle(null,marker,new Rect(x+.2,1.5,w-.4,25),2,2);
        }
    }
}


partial class Shell {
    bool tuning, orbitPaused,simMode,showRaw;
    JsonElement forecastData;
    bool Paired=>instanceInfo.S("forecast")!=""&&!showRaw&&!simMode;
    TextBlock predictionInfo, predictionStats;
    PredictionStrip strip;
    Button saveForecast;
    JsonElement CurrentSample()=>orbitPaused?frozenSnapshot:Paired?forecastData:routes;
    static int[] Slots(JsonElement r,string key)=>r.Items(key).Select(x=>x.GetInt32()).ToArray();
    JsonElement routes,tuneProgress,frozenSnapshot;
    Orbit orbit;
    Constellation rings;
    bool showRings=true;
    TextBlock orbitTitle,orbitDetail,orbitState,orbitCaption;
    Slider historyPosition;
    Button freeze;
    void FieldPanel(){
        bool capable=instanceInfo.B("routes");
        rings=new Constellation();
        orbit=new Orbit{Height=Paired?240:282};
        orbitTitle=Txt("",11,Gold,false,Mono);
        orbitState=Txt("",11,Dim,false,Mono);
        orbitDetail=Para("",13,Ink);
        orbitCaption=Para("",12,Sub);
        historyPosition=new Slider{Minimum=0,Maximum=Paired?31:11,Value=Paired?31:11,TickFrequency=1,IsSnapToTickEnabled=true,Visibility=Gone};
        if(orbitPaused){
            historyPosition.Maximum=Math.Max(0,frozenSnapshot.Items(Paired?"rows":"history").Length-1);
            historyPosition.Value=Math.Clamp(savedIndex,0,historyPosition.Maximum);
        }
        historyPosition.ValueChanged+=(_,_)=>RefreshOrbit();
        freeze=Btn("Freeze",()=>{
            if(!orbitPaused){
                frozenSnapshot=CurrentSample();orbitPaused=true;
                historyPosition.Maximum=Math.Max(0,frozenSnapshot.Items(Paired?"rows":"history").Length-1);
                historyPosition.Value=historyPosition.Maximum;
            }else orbitPaused=false;
            RefreshOrbit();
        },null,Card);
        Add(Layer(orbitTitle.Place(UI.Left),orbitState.Place(Right)).Space(0,8),
            orbit,rings,orbitDetail);
        if(capable&&!simMode)Add(Toggle("Layer constellation",showRings,v=>{showRings=v;RefreshOrbit();}).Space(0,8));
        if(Paired){
            strip=new PredictionStrip(PickForecast);
            predictionInfo=Txt("",12,Dim,false,Mono);
            predictionStats=Txt("",12,Ink,false,Mono);
            Add(predictionInfo.Space(0,5),predictionStats.Space(0,4,0,6),
                Row(Txt("●  Selected",12,Accent),Txt("●  Hit",12,Jade).Space(14),Txt("○  Miss",12,Gold)),strip.Space(0,8,0,0));
        }
        Add(historyPosition.Space(0,7),freeze.Space(0,8));
        if(capable&&instanceInfo.S("forecast")!=""&&!simMode){
            Add(Entry("\uE9D9",showRaw?"Show predictions":"Show all router lookups",()=>{
                showRaw=!showRaw;orbitPaused=false;Inspector();
            }));
            if(Paired){
                saveForecast=Entry("\uE896","Save prediction samples",()=>{
                    var snapshots=CurrentSample().Items("rows");
                    if(snapshots.Length>0)SaveText(JsonSerializer.Serialize(new{profile=selected,policy=instanceInfo.S("forecast"),samples=snapshots},new JsonSerializerOptions{WriteIndented=true}),"Aperture predictions.json");
                });
                Add(saveForecast);
            }
        }
        if(capable)Add(Entry("\uE895",simMode?"Show router":"Show cavity simulation",()=>{
            simMode=!simMode;orbitPaused=false;Inspector();
        }).Space(0,8));
        else Add(Para("Enable expert collection in Settings and load a cache profile such as Forecast to see real routes.",12,Dim).Space(0,10));
        Add(orbitCaption.Space(0,10));
        if(capable&&!simMode)Add(Para("Rings run from lower to higher observed layers. Copper marks the current lookup. Mint shows each other layer’s latest selection in the buffer. Residency is unknown.",12,Sub).Space(0,8));
        RefreshOrbit();
    }
    int savedIndex;
    void PickForecast(JsonElement snapshot,int index){
        frozenSnapshot=snapshot;
        orbitPaused=true;
        historyPosition.Maximum=Math.Max(0,snapshot.Items("rows").Length-1);
        historyPosition.Value=index;
        RefreshOrbit();
    }
    void RefreshOrbit(){
        if(orbit==null)return;
        bool router=instanceInfo.B("routes")&&!simMode;
        var sample=CurrentSample();
        var events=sample.Items(Paired?"rows":"history");
        freeze.Visibility=router&&events.Length>0?On:Gone;
        historyPosition.Visibility=router&&orbitPaused?On:Gone;
        int index=orbitPaused?Math.Clamp((int)historyPosition.Value,0,Math.Max(0,events.Length-1)):events.Length-1;
        rings.Visibility=showRings&&router?On:Gone;
        orbit.Visibility=showRings&&router?Gone:On;
        if(showRings&&router)rings.Set(events,index,Paired,(int)sample.N("experts"));
        if(router&&Paired){
            savedIndex=index;
            strip.Set(sample,events,index);
            bool prefetch=instanceInfo.S("forecast") is "pages" or "deltapages" or "deltagate" or "deltaram";
            orbitTitle.Text=orbitPaused?"FORECAST   /   PAUSED":"FORECAST   /   "+(prefetch?"PREFETCH":"OBSERVE");
            saveForecast.IsEnabled=index>=0;
            if(index<0){
                orbit.Set(0,selected=="Forecast"?128:256,[],[],true,[]);
                orbitState.Text="Waiting";
                orbitDetail.Text="Send a message to see the next expert predictions.";
                predictionInfo.Text=predictionStats.Text="";
            }else{
                var row=events[index];
                int[] ids=Slots(row,"actual"),guess=Slots(row,"guess");
                double n=row.N("proposed"),hits=row.N("correct");
                orbit.Set((int)row.N("layer"),(int)row.N("width"),ids,[],orbitPaused,guess);
                orbitState.Text=$"Call {row.N("step"):N0}";
                orbitDetail.Text="Router    "+string.Join("   ",ids);
                predictionInfo.Text=guess.Length==0?"Learning the route…":"Guess    "+string.Join("   ",guess.Select(x=>ids.Contains(x)?$"{x} ✓":$"{x} ×"));
                predictionStats.Text=n>0?$"{hits/n:P1}   ·   {hits:N0} of {n:N0} guesses hit":"Collecting predictions";
                if(orbitPaused||freeze.Content is not TextBlock t||!t.Text.StartsWith("Freeze"))
                    freeze.Content=Txt(orbitPaused?$"Resume   ·   sample {index+1} of {events.Length}":"Freeze and scrub predictions",13);
            }
            orbitCaption.Text=showRings?"Select a column to inspect predictions. Precision covers all scored guesses since load.":"Outer marks show guesses made before this layer ran. Select a column to freeze its two guesses. Precision covers all scored guesses since load.";
            if(prefetch&&index>=0){
                var row=events[index];
                orbitCaption.Text+=$" Of {row.N("scheduled"):N0} prefetch candidates, {row.N("useful"):N0} were selected. This does not measure completed reads.";
            }
        }else if(router){
            savedIndex=index;
            orbitTitle.Text=orbitPaused?"ROUTER   /   PAUSED":"ROUTER   /   BUFFERED";
            orbitState.Text=events.Length>0?$"{sample.N("count"):N0} calls":"Waiting";
            int offset=index;
            var ids=events.Length==0?Array.Empty<int>():events[offset][1].EnumerateArray().Select(i=>i.GetInt32()).ToArray();
            int layer=events.Length==0?0:events[offset][0].GetInt32();
            orbit.Set(layer,events.Length==0?128:(int)sample.N("experts"),ids,[],orbitPaused);
            orbitDetail.Text=ids.Length==0?"Send a message to reveal the first routes.":"Expert IDs    "+string.Join("   ",ids);
            orbitCaption.Text=events.Length==0?"Shows cache lookups on instrumented layers. Updates arrive in blocks.":showRings?"Buffered router selections. Physical locations and transfer times are unknown.":"Last eight selections in this lookup. Copper and mint separate the two halves. Movement illustrates order. Memory location and transfer times are unknown.";
            freeze.Content=Txt(orbitPaused?"Resume updates":"Freeze and scrub  ·  last 12 lookups",13);
        }else{
            orbitTitle.Text="CAVITY   /   SIMULATION";
            orbitState.Text=$"{frame.N("wall_ms"):0.0} ms";
            var energy=frame.Items("vessel_energy").Select(v=>v.GetDouble()).ToArray();
            orbit.Set(null,12,[],energy,false);
            orbitDetail.Text=energy.Length>0?$"Peak vessel   {Array.IndexOf(energy,energy.Max())+1:00}      Energy   {energy.Max():0.0000}":"Waiting for a simulation step";
            orbitCaption.Text=$"Particle speed follows simulated energy. This CPU field is independent of inference. Reversal errors   {frame.N("uncompute_errors"):N0}";
        }
    }
    void Tuner(){
        if(capture!="Ambient"){Add(Label("LOCAL CALIBRATION"),Para("Switch to Ambient in Lens before calibrating a normal profile.",13,Dim));return;}
        var report=instanceInfo.At("calibration");
        var rows=tuning?tuneProgress.Items("rows"):report.Items("rows");
        Add(Label("LOCAL CALIBRATION   /   "+selected.ToUpperInvariant()));
        if(tuning)Add(Para(tuneProgress.S("name"),21,Ink),Para("Testing a fixed code continuation. The app restores the model when finished.",13,Dim),
            Primary("Cancel after this step",()=>worker.Send(new{op="cancel_tune"})));
        else if(rows.Length>0)Add(Para(report.S("winner"),22,Ink),
            Para("Recommended for this checkpoint and runtime",12,Dim),Metric("Active",instanceInfo.S("tune_mode")));
        else Add(Para("Find the fastest setting that repeats the reference output.",19,Ink));
        if(rows.Length>0)Add(Label("MEDIAN REQUEST   /   32 TOKENS"));
        foreach(var r in rows){
            string name=r.S("name");
            if(r.S("error")!=""){Add(Para(name+"   ·   failed",12,Gold));continue;}
            Add(Metric(name,$"{r.N("seconds"):0.000} s"),
                Meter(rows[0].N("seconds")/Math.Max(.001,r.N("seconds"))*.8,r.B("match")?Jade:Gold),
                Para($"{r.N("tps"):0.0} tok/s   ·   "+(tuning?"measured":r.B("match")?"IDs + scores match":r.B("ids_match")?"scores differ":"IDs differ"),12,Dim).Space(0,0,0,9));
        }
        if(tuning)return;
        if(rows.Length>0){
            if(report.S("winner")!="Reference"&&report.S("key")!="")
                Add(Primary(report.B("apply")?"Restore reference":"Apply and reload",()=>{if(Safe())worker.Send(new{op="apply_tune",apply=!report.B("apply")});}));
            Add(Entry("\uE896","Save calibration",()=>SaveText(JsonSerializer.Serialize(report,new JsonSerializerOptions{WriteIndented=true}),"Aperture calibration.json")));
        }
        Add(Para("Tests threads and batch sizes. Applicable presets also test CPU placement, cache size, host misses and disabling drafts. Each setting runs twice after warmup. A change must beat both reference runs by 3% and match all 32 token IDs plus the top five scores on two separate prompts.",12,Dim).Space(0,12),
            Para("Reloads weights and clears the prompt cache. Slow models can take several minutes. These checks cover short and long code prompts.",12,Sub).Space(0,7));
        if(ready&&!busy)Add(Primary(rows.Length==0?"Calibrate this model":"Run again",()=>{
            if(Safe()&&Confirm("Run isolated local benchmarks? This reloads the model several times. Your chats stay on disk."))worker.Send(new{op="tune"});
        }));
    }
}
