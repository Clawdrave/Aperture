using System.Windows.Controls.Primitives;
namespace Aperture;

// The graph shows a local interval and a compressed overview. Both cursors
// index actual decoder calls. Several tokens can be emitted by one call.
sealed class PassPlot : PrismPlot {
    readonly JsonElement[] rows;
    readonly double[] elapsed;
    readonly double mid;
    int at,first,n;
    public Action<int> Pick;
    public PassPlot(JsonElement[] data,double median){
        rows=data;mid=median;Height=172;Focusable=true;ClipToBounds=true;
        elapsed=rows.Select(Elapsed).ToArray();
        AutomationProperties.SetName(this,"Decoder passes. Arrow keys move one pass. Home and End jump.");
        MouseLeftButtonDown+=(_,e)=>{Focus();CaptureMouse();Seek(e.GetPosition(this));};
        MouseLeftButtonUp+=(_,_)=>ReleaseMouseCapture();
        MouseMove+=(_,e)=>{if(IsMouseCaptured)Seek(e.GetPosition(this));};
        KeyDown+=(_,e)=>{
            var i=e.Key switch {Key.Left=>at-1,Key.Right=>at+1,Key.Home=>0,Key.End=>rows.Length-1,
                Key.PageUp=>at-n,Key.PageDown=>at+n,_=>int.MinValue};
            if(i==int.MinValue)return;
            Pick?.Invoke(Math.Clamp(i,0,rows.Length-1));e.Handled=true;
        };
    }
    public static double Elapsed(JsonElement s)=>s.N("graph")+s.N("sample")+s.N("scores");
    public void Set(int i){at=i;InvalidateVisual();}
    bool overview;
    void Seek(Point p){
        if(W<80||n==0)return;
        if(Mouse.LeftButton==MouseButtonState.Pressed && !dragging){overview=p.Y>127;dragging=true;}
        var count=overview?rows.Length:n;
        var i=(int)((p.X-9)/(W-18)*count);
        Pick?.Invoke((overview?0:first)+Math.Clamp(i,0,count-1));
    }
    bool dragging;
    protected override void OnLostMouseCapture(MouseEventArgs e){dragging=false;base.OnLostMouseCapture(e);}
    protected override void OnRender(DrawingContext dc){
        if(W<80)return;
        dc.DrawRectangle(Paint(Rail),null,new Rect(0,0,W,H));
        n=Math.Min(rows.Length,Math.Max(8,(int)((W-18)/8)));
        if(at<first||at>=first+n)first=Math.Clamp(at-n/2,0,rows.Length-n);
        first=Math.Min(first,rows.Length-n);
        double dx=(W-18)/n,dy=86/Math.Max(1,elapsed.Skip(first).Take(n).Max());
        double cx=9+(at-first+.5)*dx;
        dc.DrawRoundedRectangle(Paint("#393437"),null,new Rect(cx-dx*.5,4,dx,119),3,3);
        foreach(double y in new[]{23.0,66,109})dc.DrawLine(new Pen(Paint(Line),1),new(9,y),new(W-9,y));
        for(int j=0;j<n;j++){
            int i=first+j;
            var s=rows[i];double x=9+(j+.5)*dx,y=109;
            double width=Math.Min(16,dx*.72);
            void Segment(double us,string color){
                double h=us*dy;
                if(h<=0)return;
                dc.DrawRectangle(Paint(color),null,new(x-width/2,y-h,width,h));
                y-=h;
            }
            dc.PushOpacity(i==at?1:.78);
            Segment(s.N("graph"),s.N("prompt")>0?"#7CAFF4":Jade);
            Segment(s.N("sample"),Gold);
            Segment(s.N("scores"),Accent);
            dc.Pop();
            if(s.N("tested")>0||s.B("repeat"))
                dc.DrawRoundedRectangle(Paint(Gold),null,new(x-width/2,114,width,3),1.5,1.5);
        }
        if(mid>0&&mid*dy<=86){
            var line=new Pen(Paint("#CCEDE7"),.7){DashStyle=DashStyles.Dot};
            dc.DrawLine(line,new(9,109-mid*dy),new(W-9,109-mid*dy));
        }
        Dot(dc,new(cx,11),3.5,Ink);
        int bins=Math.Min(rows.Length,Math.Max(1,(int)((W-18)/3)));
        double scale=23/Math.Max(1,Math.Sqrt(elapsed.Max())),step=(W-18)/bins;
        for(int j=0;j<bins;j++){
            int a=j*rows.Length/bins,b=(j+1)*rows.Length/bins;
            double peak=0;for(int i=a;i<b;i++)peak=Math.Max(peak,elapsed[i]);
            double h=Math.Max(1,Math.Sqrt(peak)*scale);
            dc.DrawRectangle(Paint(a<=at&&at<b?Ink:b>first&&a<first+n?Jade:"#545458"),null,
                new Rect(9+(j+.5)*step-Math.Min(2,step*.68)/2,159-h,Math.Min(2,step*.68),h));
        }
        double unit=(W-18)/rows.Length;
        dc.DrawRoundedRectangle(null,new Pen(Paint("#70C3A88C"),1),new Rect(8+first*unit,130,unit*n+2,34),4,4);
    }
}

partial class Shell {
    int passCursor=-1,cacheCursor=-1;
    bool pulseCache;
    void TimingControls(){
        if(capture!="Replay"||loading||busy||rebuilding)return;
        bool running=instanceInfo.S("scores") is "pipeline" or "relay";
        bool fence=instanceInfo.B("fence");
        bool canFence=(selected is "Sprint" or "Echo") && cfg.B("record_routes");
        bool recording=cfg.B("record_tokens");
        var record=Toggle("Save token scores with replies",recording);
        var split=Toggle("Overlap token scores",running&&recording);
        split.IsEnabled=recording;
        bool adaptive=instanceInfo.B("stride");
        var stride=Toggle("Adapt draft length",adaptive);
        var current=instanceInfo.S("flow","off");
        string[] policies={"off","direct","window","decay","hybrid"};
        var policy=current;
        var strip=new UniformGrid{Rows=1,Columns=5};
        var hint=Para("",12,Dim);
        void RefreshPolicy(){
            hint.Text=policy switch{
                "direct"=>"Same placement. Maps single-token CPU misses directly to distinct empty GPU slots.",
                "window"=>"Bench only. Upload if used more often than the outgoing expert over the last 32 single-token visits.",
                "decay"=>"Bench only. Require stronger recent usage, with older visits counting less.",
                "hybrid"=>"Bench only. Require at least one prior visit and match or beat the outgoing expert’s count.",
                _=>"Use the original decoder’s cache decisions and slot assignment."
            };
            strip.Children.Clear();
            foreach(string key in policies){
                bool on=key==policy;
                var title=key=="off"?"Stock":char.ToUpperInvariant(key[0])+key[1..];
                var option=Btn(Txt(title,11.5,on?Jade:Dim,on),()=>{
                    policy=key;RefreshPolicy();Check(null,null);
                    ((Button)strip.Children[Array.IndexOf(policies,key)]).Focus();
                },"Expert cache "+title,on?"#20362F":Rail);
                option.Padding=new(2,7,2,7);strip.Children.Add(option);
            }
        }
        var probe=Toggle("Wait after each expert upload batch",fence);
        probe.IsEnabled=canFence;
        var reload=Entry("\uE72C","Reload Replay with these settings",()=>{
            if(!Safe()||loading)return;
            if(record.IsChecked!=recording)
                worker.Send(new{op="settings",values=new{record_tokens=record.IsChecked==true}});
            LoadCapture("Replay",scores:split.IsChecked==true?"relay":"reference",fence:canFence&&probe.IsChecked==true,stride:selected=="Echo"&&stride.IsChecked==true,flow:policy);
        });
        reload.IsEnabled=false;
        void Check(object sender,RoutedEventArgs e){
            split.IsEnabled=record.IsChecked==true;
            if(!split.IsEnabled)split.IsChecked=false;
            reload.IsEnabled=policy!=current||stride.IsChecked!=adaptive||split.IsChecked!=running||probe.IsChecked!=fence||record.IsChecked!=recording;
        }
        stride.Checked+=Check;stride.Unchecked+=Check;
        record.Checked+=Check;record.Unchecked+=Check;
        split.Checked+=Check;split.Unchecked+=Check;probe.Checked+=Check;probe.Unchecked+=Check;
        if(selected is "Sprint" or "Echo"){
            RefreshPolicy();
            Add(Label("EXPERT CACHE    /    "+(current=="off"?"STOCK":current.ToUpperInvariant())),
                strip.Space(0,5),hint.Space(0,6),Para("Window, Decay and Hybrid can change replies. Use Lab → Bench to compare them.",12,Gold).Space(0,5));
        }
        Add(Label("REPLAY EXPERIMENTS"));
        if(selected=="Echo")Add(stride.Space(0,6),Para("Benchmark only. Stride adjusts from 8 to 16 tokens. Some tasks have missed their token limit. Disable and reload to chat.",12,Dim).Space(0,4));
        Add(record.Space(0,6),
            Para("This setting persists across modes. Saved scores may include reasoning and control tokens.",12,Dim).Space(0,4),
            split.Space(0,8),Para("CPU workers rank and score tokens alongside decoding, including accepted drafts.",12,Dim).Space(0,4),
            probe.Space(0,8),
            Para(canFence?"Includes outstanding backend work and changes timing. Leave off for speed tests.":"Requires Sprint or Echo with expert ID collection enabled.",12,Dim).Space(0,4),
            reload,Para("Reloading clears the current replay. Experiments reset when you leave Replay.",12,Sub));
    }
    void TimingView(JsonElement[] rows,JsonElement[] events){
        var summary=dispatch.At("summary");
        int dropped=(int)summary.N("first_event");
        var chart=new PassPlot(rows,summary.N("p50"));
        var title=Txt("",14,Ink,true,Mono);
        var duration=Txt("",14,Jade,true,Mono);
        var strip=Col();
        var captions=Para("",12,Dim);
        var details=Para("",12,Dim);
        var evidence=Para("",12,Gold);
        var slider=new Slider{Minimum=0,Maximum=rows.Length-1,TickFrequency=1,IsSnapToTickEnabled=true};
        AutomationProperties.SetName(slider,"Decoder pass");
        int focus=-1;
        var cache=Entry("\uE9D9","See these expert lookups",()=>{cacheCursor=focus;pulseCache=true;Inspector();});
        var lens=Entry("\uE8A7","Inspect this token in Lens",()=>PickReplay());
        void Choose(int i){
            if(slider.Value!=i){slider.Value=i;return;}
            passCursor=i;chart.Set(i);
            var r=rows[i];int t=(int)r.N("token"),count=(int)r.N("count");
            title.Text=$"Pass {i+1+summary.N("first_pass"):N0}   /   {dispatch.N("passes"):N0}";
            duration.Text=$"{PassPlot.Elapsed(r)/1000:N2} ms";
            int start=(int)r.N("from")-dropped, end=(int)r.N("until")-dropped;
            focus=-1;
            string message="";
            if(end>start){
                if(start<0)message="Lookup details expired for this pass.";
                else{
                    focus=Enumerable.Range(start,end-start).MaxBy(j=>events[j].N("wait"));
                    double waits=0,fences=0,bytes=0;
                    for(int j=start;j<end;j++){
                        var e=events[j];waits+=e.N("wait");bytes+=e.N("bytes");fences+=Math.Max(0,e.N("fence"));
                    }
                    message=$"{end-start} lookups   ·   {waits/1000:N2} ms route wait   ·   {bytes/1048576:0.00} MiB";
                    if(instanceInfo.B("fence"))message+=$"\n{fences/1000:N2} ms extra synchronization";
                }
            }
            cache.IsEnabled=focus>=0;cache.Visibility=events.Length>0?On:Gone;
            evidence.Text=message;evidence.Visibility=message.Length>0?On:Gone;
            string kind=r.N("prompt")>0?$"Prompt · {r.N("prompt"):N0} inputs":r.B("restore")?"Restored checkpoint":r.B("repeat")?"Re-evaluation":r.N("tested")>0?"Draft verification":"Decode";
            captions.Text=$"{kind}   ·   +{r.N("at")/1000:N1} ms   ·   {(r.B("sync")?"synchronized":"submitted only")}";
            details.Text=$"Model {r.N("graph")/1000:N2} ms    Sample {r.N("sample")/1000:N2} ms    Output {r.N("scores")/1000:N2} ms";
            if(r.N("tested")>0||r.B("repeat"))details.Text+=$"\n{r.N("tested")} new drafts tested   ·   {r.N("accepted")} credited   ·   {count} emitted";
            strip.Children.Clear();lens.IsEnabled=count>0;
            if(count>0){
                if(selectedStep<t||selectedStep>=t+count)selectedStep=t;
                var line=new WrapPanel();
                for(int j=t;j<t+count;j++){
                    int index=j;
                    bool on=index==selectedStep;
                    string name=PrismPlot.Token(replayPieces[index]);
                    var b=Btn(Txt($"{index+1}  {name}",14,on?Ground:Ink,on,Mono),
                        ()=>{selectedStep=index;Choose(i);},$"Select token {index+1}",on?Jade:Card);
                    b.MaxWidth=244;b.Padding=new(10,4,10,5);line.Children.Add(b.Space(0,0,4,3));
                }
                strip.Children.Add(line);
            }else strip.Children.Add(Txt("No emitted token",13,Dim));
        }
        slider.ValueChanged+=(_,_)=>Choose((int)slider.Value);
        chart.Pick=Choose;
        int pos=passCursor;
        if(pos<0)pos=Array.FindIndex(rows,s=>s.N("token")<=selectedStep&&selectedStep<s.N("token")+s.N("count"));
        Choose(pos<0?rows.Length-1:pos);
        if(rows.Any(s=>s.N("lane")>=3))
            Add(Txt("SCORE OVERLAP    /    ACTIVE",11,Jade,true,Mono).Space(0,1,0,6));
        if(summary.N("single")>0)
            Add(Layer(Txt($"Median  {summary.N("p50")/1000:0.00} ms",15,Ink,true).Place(UI.Left),
                 Txt($"p95  {summary.N("p95")/1000:0.00} ms",13,Jade,true,Mono).Place(Right)),
                 Para($"{summary.N("single"):N0} single-token passes   ·   {rows.Length:N0} passes shown",12,Sub));
        Add(Box(chart,Rail,11,2).Space(0,7),slider,
            Row(Txt("●  Model",12,Jade),Txt("●  Sample",12,Gold).Space(12),Txt("●  Output",12,Accent).Space(12),Txt("●  Prompt",12,"#7CAFF4").Space(12)),
            Box(Col(Layer(title.Place(UI.Left),duration.Place(Right)),captions.Space(0,5),strip.Space(0,10),details,evidence.Space(0,5)),Rail,10,13).Space(0,10),
            lens,cache);
        var candidates=Enumerable.Range(0,rows.Length).Where(i=>rows[i].N("prompt")==0&&rows[i].B("sync")&&rows[i].N("count")>0).ToArray();
        if(candidates.Length>0)Add(Entry("\uE916","Jump to slowest decode pass",()=>Choose(candidates.MaxBy(i=>PassPlot.Elapsed(rows[i])))));
        int tested=(int)rows.Sum(s=>s.N("tested"));
        if(tested>0){
            var accepted=rows.Sum(s=>s.N("accepted"));
            Add(Metric("Draft tokens",$"{accepted:N0} credited  /  {tested:N0} tested"),
                Entry("\uE8AB","Jump to longest draft",()=>Choose(Enumerable.Range(0,rows.Length).MaxBy(i=>rows[i].N("tested")))));
        }
        Add(Para("Scrub the lower strip to travel through the reply. It compresses peaks. Bars above use a linear scale. The dotted line marks the median. Gold ticks mark draft passes.",12,Dim).Space(0,8),
            Para("Host timings include model calls, selection with any score setup, and output preparation. Background scoring and gaps between calls are excluded.",12,Dim).Space(0,5),
            Para("Timing exports include expert IDs when collected. Token text stays out of this file.",12,Sub),
            Entry("\uE896","Export pass measurements",()=>SaveText(dispatch.GetRawText(),"Aperture timing.json")));
        TimingControls();
    }
}