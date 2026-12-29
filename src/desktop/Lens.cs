using System.Windows.Controls.Primitives;
namespace Aperture;

partial class Shell {
    string capture="Ambient";
    bool preferRings=true;
    string lensStyle="Arcs";
    bool lensCompatible,showRiver=true,prismReplay,forking;
    int requestedLayer=-1,requestedHead,selectedHead,viewMid=-1;
    int? preferredIndex;
    Action livePaint;
    readonly List<JsonElement> liveSamples=[];
    TextBlock branchPreview;
    string branchBuffer="";
    bool liveQueued;
    void RecordSample(JsonElement sample){
        if(sample.At("attention").Items("heads").Length==0||liveSamples.Count>=1024)return;
        liveSamples.Add(sample);
        if(liveQueued||panelType!="Inspector"||inspectorMode!="Lens"||livePaint==null)return;
        // All observations stay in the log. Render just the newest at the next frame.
        liveQueued=true;
        EventHandler update=null;
        update=(_,_)=>{
            CompositionTarget.Rendering-=update;
            liveQueued=false;
            if(panelType=="Inspector"&&inspectorMode=="Lens"&&busy)livePaint?.Invoke();
        };
        CompositionTarget.Rendering+=update;
    }
    void LoadCapture(string mode,int layer=-1,int head=0,string scores="reference",bool fence=false,bool stride=false,string flow="off"){
        if(!Safe()||loading)return;
        if(mode!="Ambient"&&!lensCompatible){Flash("Choose Inkling, Qwen3.8 or Qwen3-VL first.");return;}
        selectedHead=0;viewMid=-1;
        loading=true;ready=false;UpdateStatus();
        worker.Send(new{op="capture",mode,layer,head,scores,fence,stride,flow});
    }
    void CaptureBar(){
        var row=new UniformGrid{Rows=1,Columns=4};
        foreach(string v in new[]{"Ambient","Replay","Live","Microscope"}){
            var on=v==capture;
            var btn=Btn(Txt(v,ActualWidth<950?11.5:13,on?Jade:Dim,on),()=>{if(!on)LoadCapture(v,requestedLayer,requestedHead);},"Capture "+v,on?"#20362F":Rail);
            btn.IsEnabled=!busy&&!loading&&!rebuilding&&(v=="Ambient"||lensCompatible)&&(v!="Replay"||supportsAfter);
            if(v=="Replay"&&!supportsAfter)btn.ToolTip="Choose Inkling Standard, Fast, Sprint, Echo or Qwen3.8 Standard or Fast.";
            btn.Padding=new(3,7,3,7);row.Children.Add(btn);
        }
        Add(row.Space(0,0,0,8));
        if(capture=="Replay")return;
        if(capture=="Ambient"){
            if(supportsAfter && !loading){
                bool accelerated=instanceInfo.S("scores")=="relay";
                var relay=Entry("\uE945",accelerated?"Restore standard scoring":"Use Relay for token scores",()=>{
                    LoadCapture("Ambient",scores:accelerated?"reference":"relay");
                });
                relay.IsEnabled=!busy&&!rebuilding;
                Add(relay,Para(accelerated?"Relay is active until you change model or capture mode. It works on scored replies without saving a replay.":"Reload to calculate token probabilities alongside generation. Works with saved token scores and scored Bench runs. No change to what you save.",12,accelerated?Jade:Dim).Space(0,3,0,8));
            }
            Add(Para(lensCompatible?"Ambient skips attention capture. Live samples one head every fourth step. Microscope records up to four heads each step.":"Attention capture supports Inkling, Qwen3.8 and Qwen3-VL text profiles.",12,Dim));
            Add(Para(supportsAfter?"Replay keeps this profile’s generation settings. A private token buffer lets you examine the last completed turn on demand.":"Replay is available with Inkling Standard, Fast, Sprint, Echo and the base or Fast Qwen3.8 profile.",13,Jade).Space(0,10));
            if(lensCompatible)Add(Para("Live and Microscope reload at 4K with Flash Attention, drafting and tools off. Recordings can include reasoning, prompt fragments and expert IDs. Speed and output can change.",12,Gold).Space(0,7));
        }else{
            var layer=Input(requestedLayer<0?"auto":requestedLayer.ToString()).Size(60,34);
            var head=Input(requestedHead.ToString()).Size(48,34);
            layer.Padding=head.Padding=new(4,2,4,2);
            layer.VerticalContentAlignment=head.VerticalContentAlignment=VerticalAlignment.Center;
            AutomationProperties.SetName(layer,"Zero-based layer or auto");
            AutomationProperties.SetName(head,"First head index");
            var apply=Btn("Reload",()=>{
                int l=-1;
                if(layer.Text.Trim().ToLowerInvariant()!="auto"&&(!int.TryParse(layer.Text,out l)||l<0||l>127)||!int.TryParse(head.Text,out int h)||h<0||h>127){
                    Flash("Use auto or a layer index, and a head index from 0 to 127.");return;}
                LoadCapture(capture,l,h);
            },"Reload layer and head",Card);
            apply.IsEnabled=!busy&&!loading;
            var settings=Row(Txt("Layer",12,Dim),layer.Space(6),Txt("Head",12,Dim).Space(10),head.Space(6),apply.Space(10));
            Add(new Expander{Header=Txt((capture=="Live"?"Every 4 steps":"Every step")+"   /   4K · Tools off · Local recording",12,Gold),
                Content=Col(settings.Space(0,8),Para("Zero-based indices. Auto finds the first compatible layer. Use Ambient to return to the normal decoder.",12).Space(0,7))});
        }
    }
    void LensPanel(){
        livePaint=null;
        panelCol.Width=new(Math.Clamp(ActualWidth-490,354,490));Resize();
        CaptureBar();
        if(loading){Add(Label("LOADING DECODER"));return;}
        if(capture=="Replay"&&viewMid<0){ReplayPanel();return;}
        if(busy&&!forking){
            if(capture=="Replay")return;
            if(capture=="Ambient"){Add(Label("ATTENTION OFF"));return;}
            LiveLens();return;
        }
        if(traces.Count>0){
            var (mid,total)=traces[^1];
            if(viewMid>0&&traces.Any(x=>x.Item1==viewMid))mid=viewMid;
            traceId=mid;
            worker.Send(new{op="trace",sid,mid});return;
        }
        Add(Label("ATTENTION   /   NO CAPTURE"),Para(capture=="Ambient"?"Choose Live or Microscope, then send a message. Select a measured token to see which earlier positions it attended to.":"Send a message to begin recording. The graph shows measured attention from the active layer.",14));
    }
    // Both plots use the same measured prediction. Do not substitute older routes.
    (StackPanel,Action<JsonElement>) PlotStack(KeyArcs graph){
        var disk=new Constellation{Height=294};
        var orbit=new KeyOrbit();
        var detail=Txt("",12,Ink,false,Mono);
        disk.Readout=value=>detail.Text=value;
        var dial=Col(disk,detail.Place(Mid),Para("Mint marks selected experts. Copper highlights one layer. Inner rings are earlier layers. Hover or use ↑ ↓.",12,Sub).Space(0,5));
        var note=Para("Clockwise from the top in key order. The center ring shows displayed mass in mint, other keys in gray and residual in gold.",12,Dim);
        var control=new UniformGrid{Rows=1,Columns=3};
        var stack=Col(control.Space(2,3,2,5),graph,orbit,note,dial);
        JsonElement latest=default;
        bool? hasRoutes=null;
        void Switch(){
            string style=hasRoutes!=true&&lensStyle=="Experts"?"Arcs":lensStyle;
            control.Children.Clear();
            foreach(var view in new[]{"Arcs","Orbit","Experts"}){
                bool active=style==view;
                var b=Btn(Txt(view,12,active?Jade:Dim,active),()=>{
                    lensStyle=view;Switch();
                },view=="Experts"?"Expert constellation":"Attention "+view,active?"#20362F":Rail);
                b.Padding=new(2,6,2,6);b.IsEnabled=view!="Experts"||hasRoutes==true;
                control.Children.Add(b);
            }
            graph.Visibility=style=="Arcs"?On:Gone;
            orbit.Visibility=note.Visibility=style=="Orbit"?On:Gone;
            dial.Visibility=style=="Experts"?On:Gone;
            graph.ShowOrbit(style=="Orbit"?orbit:null);
            if(style=="Experts")disk.Snapshot(latest);
        }
        void Draw(JsonElement a){
            latest=a;
            bool found=a.At("routes").ValueKind==JsonValueKind.Array&&a.At("routes").GetArrayLength()>0;
            if(found!=hasRoutes){hasRoutes=found;Switch();}
            else if(found&&lensStyle=="Experts")disk.Snapshot(a);
        }
        orbit.Visibility=note.Visibility=dial.Visibility=Gone;
        return (stack,Draw);
    }
    void LiveLens(){
        var line=Txt("Waiting for the first sample…",14,Dim);
        var arcs=new KeyArcs();var mass=Txt("",12,Dim);
        var (plot,draw)=PlotStack(arcs);var graph=Box(plot,Rail,12,6);
        Add(Label("ATTENTION   /   RECORDING"),line.Space(0,0,0,7),graph,mass.Space(0,8),
            Primary("Pause & inspect",()=>{RestoreQueue();worker.Send(new{op="stop"});}),
            Para("Ends this generation and keeps the partial reply. Continue from a recorded candidate in a new chat.",12,Sub).Space(0,7));
        livePaint=()=>{
            if(liveSamples.Count==0)return;
            var row=liveSamples[^1];var a=row.At("attention");var head=a.Items("heads")[0];
            line.Text=$"L{a.N("layer")}   H{head.N("head")}     {PrismPlot.Token(a.S("query"))}   →   {Piece(row)}";
            var other=arcs.Set(a,head);draw(a);
            mass.Text=$"Step {a.N("step")+1}     Other keys  {other:P1}     Sink / residual  {head.N("sink"):P1}";
        };
        livePaint();
    }
    void RenderLens(JsonElement tr,bool replay,bool rebuilt=false,bool offline=false){
        PanelBase("Inspector");Tabs();if(!offline)CaptureBar();
        var all=tr.Items("records");
        var indexes=Enumerable.Range(0,all.Length).Where(i=>all[i].At("attention").Items("heads").Length>0).ToArray();
        if(indexes.Length==0){
            Add(Label("NO ATTENTION ROWS"),Para(all.Any(r=>r.At("attention").B("unmapped"))?"Cache positions changed. This recording cannot be mapped safely.":"For new recordings, choose Live or Microscope and a compatible attention layer. Scores alone cannot recover attention.",13));
            if(all.Length>0)Add(Entry("\uE9D9","Open token scores",()=>ShowTrace(traceId,all.Length)));
            return;
        }
        var rows=indexes.Select(i=>all[i]).ToArray();
        if(rebuilt){
            var backTo=Btn(Txt(offline?"‹  Recordings":"‹  Choose tokens",13,Jade),()=>{if(offline)OpenLab("Library");else PickReplay();},"Choose tokens",Card);
            var matches=rows.Count(x=>x.B("same"));
            Add(Layer(backTo.Place(UI.Left),Txt($"{matches}/{rows.Length} matched    ·    {(offline?"Saved":reconstructed.B("cached")?"Cached":reconstructed.N("seconds").ToString("0.00")+" s")}",12,Dim,false,Mono).Place(Right)));
        }
        var titleLine=Txt("",12,Gold,false,Mono);
        var readout=Txt("",12,Dim,false,Mono);
        var picked=Txt("",18,Accent,true,Mono);
        var prediction=Txt("",16,Ink,true,Mono);
        var heads=new UniformGrid{Rows=1,Columns=rows[0].At("attention").Items("heads").Length};
        var graph=new KeyArcs();
        var (plot,draw)=PlotStack(graph);
        var river=new MassRiver();
        var sourceLegend=new WrapPanel();
        var other=Para("",12,Dim);
        var choice=Col();
        var slider=new Slider{Minimum=0,Maximum=rows.Length-1,IsSnapToTickEnabled=true,TickFrequency=1};
        AutomationProperties.SetName(slider,"Recorded attention sample");
        var ranks=new UniformGrid{Rows=1,Columns=rows.Length};
        var marks=new Border[rows.Length];
        int at=-1;
        void Choose(int pos){
            pos=Math.Clamp(pos,0,rows.Length-1);
            if(pos==at)return;
            if(rebuilt&&at>=0)marks[at].BorderThickness=new Thickness(0);
            if(rebuilt)marks[pos].BorderThickness=new Thickness(1);
            at=pos;slider.Value=pos;
            var row=rows[pos];var a=row.At("attention");var h=a.Items("heads");
            selectedHead=Math.Clamp(selectedHead,0,h.Length-1);
            var head=h[selectedHead];
            titleLine.Text=$"{a.S("mode").ToUpperInvariant()}    /    L{a.N("layer")}   H{head.N("head")}";
            readout.Text=$"{pos+1} / {rows.Length} samples";
            picked.Text=PrismPlot.Token(a.S("query"));prediction.Text=Piece(row);
            heads.Children.Clear();
            for(int j=0;j<h.Length;j++){
                int n=j;bool on=j==selectedHead;
                var b=Btn(Txt("H"+h[j].N("head"),12,on?Jade:Dim,on,Mono),()=>{selectedHead=n;at=-1;Choose(pos);},"View head "+h[j].N("head"),on?"#20362F":Rail);
                b.Padding=new(4,5,4,5);heads.Children.Add(b);
            }
            var remaining=graph.Set(a,head);draw(a);
            other.Text=$"Query #{a.N("position")+1:N0}   ·   Other keys {remaining:P1}   ·   Sink / residual {head.N("sink"):P1}";
            if(showRiver)river.Set(rows,pos,selectedHead);
            sourceLegend.Children.Clear();
            var sources=head.Items("sources");
            if(sources.Length==8){
                for(int i=0;i<8;i++)if(sources[i].GetDouble()>0)
                    sourceLegend.Children.Add(Txt($"{MassRiver.Names[i]} {sources[i].GetDouble():P1}",12,MassRiver.Colors[i]).Space(0,0,12,4));
            }else sourceLegend.Children.Add(Txt($"Prompt {head.N("prompt"):P1}    ·    Reply {head.N("generated"):P1}    ·    Sink {head.N("sink"):P1}",12,Dim));
            choice.Children.Clear();
            if(rebuilt){
                if(!offline)selectedStep=(int)a.N("step");
                Ranking(choice,row);
                ResearchControls(choice,row,head,offline);
            }else Candidates(choice,row,indexes[pos],replay);
        }
        if(rebuilt){
            for(int j=0;j<rows.Length;j++){
                int n=j;
                var token=rows[n];
                var marker=Box(null,token.B("same")?"#538F7D":Gold,2,0,Ink);
                marker.BorderThickness=new Thickness(0);
                marker.Height=8;marks[n]=marker;
                string tip=$"Step {token.At("attention").N("step")+1}   {Piece(token)}   ·   rank {token.N("rank")}";
                var b=Btn(marker,()=>Choose(n),tip);
                b.HorizontalContentAlignment=HorizontalAlignment.Stretch;
                b.Padding=new(1,4,1,4);b.Height=18;
                ranks.Children.Add(b);
            }
            Add(ranks.Space(0,4),Txt("Mint   top match       Gold   different replay leader",11,Dim));
        }
        graph.Jump=absolute=>{
            var target=Array.FindIndex(rows,x=>x.At("attention").N("position")==absolute);
            if(target>=0)Choose(target);
            else if(rebuilt&&!offline&&absolute+1>=rows[0].At("attention").N("prompt_n")){
                selectedStep=absolute+1-(int)rows[0].At("attention").N("prompt_n");PickReplay();
            }else Flash("That position has no recorded query. Only its weight was captured.");
        };
        river.Jump=Choose;
        slider.ValueChanged+=(_,_)=>Choose((int)slider.Value);
        var back=Small("\uE76B","Previous sample",()=>Choose(at-1));
        var forward=Small("\uE76C","Next sample",()=>Choose(at+1));
        var track=new DockPanel();DockPanel.SetDock(back,Dock.Left);DockPanel.SetDock(forward,Dock.Right);
        track.Children.Add(back);track.Children.Add(forward);track.Children.Add(slider.Space(6,6,6));
        var play=Btn(Txt("Play",12,Jade,true),()=>{},"Play recorded samples","#20362F");
        var pause=Btn(Txt("Pause",12,Gold,true),()=>{},"Pause recorded samples",Card);
        play.Width=pause.Width=56;play.Padding=pause.Padding=new(3,4,3,4);
        var timer=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(490)};
        void Halt(){timer.Stop();play.Visibility=On;pause.Visibility=Gone;}
        play.Click+=(_,_)=>{if(at==rows.Length-1)Choose(0);play.Visibility=Gone;pause.Visibility=On;timer.Start();};
        pause.Click+=(_,_)=>Halt();
        timer.Tick+=(_,_)=>{
            if(!track.IsVisible||at>=rows.Length-1){Halt();return;}
            Choose(at+1);
            if(at>=rows.Length-1)Halt();
        };
        track.Unloaded+=(_,_)=>Halt();
        slider.PreviewMouseDown+=(_,_)=>Halt();
        slider.PreviewKeyDown+=(_,_)=>Halt();
        play.IsEnabled=rows.Length>1;pause.Visibility=Gone;
        DockPanel.SetDock(play,Dock.Left);DockPanel.SetDock(pause,Dock.Left);
        track.Children.Insert(0,play);track.Children.Insert(0,pause);
        var pair=new UniformGrid{Rows=1,Columns=2};
        pair.Children.Add(Col(Txt("QUERY",11,Sub,false,Mono),picked));pair.Children.Add(Col(Txt(rebuilt?"ORIGINAL TOKEN":"NEXT TOKEN",11,Sub,false,Mono),prediction));
        var riverBox=Col(river.Space(0,7),sourceLegend.Space(0,4));
        riverBox.Visibility=showRiver?On:Gone;
        Add(Layer(titleLine.Place(UI.Left),readout.Place(Right)).Space(0,14,0,9),pair,heads.Space(0,9),
            Box(plot,Rail,12,5).Space(0,6),other.Space(0,6),track,
            Toggle("Context river",showRiver,v=>{
                showRiver=v;riverBox.Visibility=v?On:Gone;
                if(v)river.Set(rows,at,selectedHead);
            }),riverBox,choice,Para("Arcs and Orbit show up to seven keys including self. Playback steps through recorded samples at a fixed pace. The river uses measured weight. Unmapped includes template, mixed and ambiguous tokens. Dark space is residual mass.",12,Sub).Space(0,10),
            offline?Entry("\uE72B","Return to Library",()=>OpenLab("Library")):rebuilt?Col(Entry("\uE896","Export replay JSON",()=>SaveText(JsonSerializer.Serialize(new{source="recomputed",seconds=reconstructed.N("seconds"),records=rows}),"Aperture replay.json")),Entry("\uE74E","Save to private library",()=>SaveWindow(rows))):
            Entry("\uE9D9","All scores & export",()=>ShowTrace(traceId,all.Length)));
        int start=rebuilt?Array.FindIndex(rows,r=>r.At("attention").N("step")==selectedStep):Array.FindIndex(indexes,i=>i==preferredIndex);
        if(start<0)start=Enumerable.Range(0,rows.Length).Where(i=>rows[i].S("channel")=="content")
            .OrderBy(i=>rows[i].N("logprob")).DefaultIfEmpty(0).First();
        preferredIndex=null;Choose(start);
    }
    void Candidates(StackPanel dest,JsonElement row,int index,bool replay){
        dest.Children.Add(Label("BRANCH FROM THIS TOKEN"));
        if(busy||!replay||row.S("channel")!="content"){
            dest.Children.Add(Para(replay?"Select an answer token to branch.":"Branching requires the latest captured reply and its loaded model.",12,Dim));return;
        }
        int id=traceId;
        foreach(var (c,j) in row.Items("top").Select((c,j)=>(c,j)).Prepend((row,-1))){
            if(j>=0&&c.S("id")==row.S("id"))continue;
            if(c.S("id")==""||c.Items("bytes").Length<1)continue;
            var token=Txt(Piece(c),13,j<0?Accent:Ink,false,Mono).Space(0,0,132);
            var info=Row(Txt(Percent(Prob(c)),12,Dim,false,Mono),Txt(j<0?"Resume ↗":"Branch ↗",12,j<0?Accent:Jade).Space(9));
            var btn=Btn(Layer(token,info.Place(Right)),()=>BranchFrom(id,index,j,c),j<0?"Resume in new chat":"Branch with "+Piece(c),Rail);
            btn.Padding=new(10,7,10,7);dest.Children.Add(btn.Space(0,1));
        }
    }
    void BranchFrom(int id,int index,int pick,JsonElement token){
        if(!Safe()||!ready||loading||sid==null)return;
        if(prompt.Text.Length>0||files.Count>0||microphone!=null||pendingTurns.Count>0){Flash("Finish or clear the current draft before branching.");return;}
        completedTurn=false;forking=busy=true;watch.Restart();branchBuffer="";
        pendingDraft=null;runningText.Visibility=On;runningText.Text="Generating a new branch…";
        PanelBase("Inspector");Add(Label("NEW BRANCH   /   "+Piece(token)),Para("The original chat stays intact. Stop to discard this continuation.",13,Dim));
        branchPreview=Para("",15,Ink);Add(branchPreview.Space(0,12));
        worker.Send(new{op="fork",sid,mid=id,index,pick});UpdateStatus();RefreshControls();
    }
}
