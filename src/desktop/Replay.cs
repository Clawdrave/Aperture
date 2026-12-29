using System.Windows.Controls.Primitives;
namespace Aperture;

partial class Shell {
    JsonElement dispatch,shadow;
    bool supportsAfter,rebuilding,showReconstruction;
    int replayMid=-1,selectedStep,replaySpan=8,replayLayer=-1,replayHead;
    string replaySid="",replayIssue="";
    string[] replayPieces=[];
    Button replayShortcut;
    JsonElement reconstructed;
    bool HasSnapshot()=>capture=="Replay"&&replayMid>0&&replaySid==sid&&replayPieces.Length>0;

    void ExpireSnapshot(){
        if(replayShortcut!=null){replayShortcut.Visibility=Gone;replayShortcut=null;}
        replaySid="";replayMid=-1;replayPieces=[];replayIssue="";
        pulseCache=false;cacheCursor=passCursor=-1;dispatch=shadow=default;reconstructed=default;showReconstruction=false;selectedStep=0;
    }
    void SnapshotEvent(JsonElement ev){
        if(capture!="Replay"||sid!=ev.S("sid"))return;
        ExpireSnapshot();dispatch=ev.At("dispatch");replaySid=sid;replayMid=(int)ev.N("mid");
        replayPieces=ev.Items("pieces").Select(t=>t.GetString()??"").ToArray();
        selectedStep=Math.Max(0,replayPieces.Length-1);
        while(selectedStep>0&&(replayPieces[selectedStep].StartsWith("<|")||!replayPieces[selectedStep].Any(char.IsLetterOrDigit)))selectedStep--;
    }
    void PickReplay(){
        showReconstruction=false;viewMid=-1;inspectorMode="Lens";
        if(panelType=="Inspector")Inspector();else OpenPanel("Inspector");
    }
    void RequestReplay(int layer,int head,bool atlas=false,int omit=-1){
        if(!HasSnapshot()||!Safe()||loading||!ready)return;
        replayLayer=layer;replayHead=head;selectedHead=0;
        int count=atlas||omit>=0?1:Math.Min(replaySpan,replayPieces.Length);
        int start=Math.Clamp(selectedStep-count/2,0,replayPieces.Length-count);
        rebuilding=true;reconstructed=default;replayIssue="";
        UpdateStatus();Inspector();
        worker.Send(new{op="reconstruct",sid,mid=replayMid,start,count,layer,head,atlas,omit});
    }
    void ReceiveReplay(JsonElement ev){
        if(!rebuilding||!HasSnapshot()||ev.S("sid")!=sid||ev.N("mid")!=replayMid)return;
        replayIssue=ev.S("error");
        if(replayIssue!="")showReconstruction=false;
        if(replayIssue!="")return;
        reconstructed=ev;showReconstruction=true;
    }
    void ReplayIdle(){
        rebuilding=false;UpdateStatus();
        if(panelType=="Inspector"&&inspectorMode=="Lens")Inspector();
    }
    void ReplayPanel(){
        if(rebuilding){
            Add(Label("REPLAY   /   COMPUTING"),Para("Replaying the exact prefix in a temporary context. Your reply stays unchanged.",14,Ink),
                new ProgressBar{IsIndeterminate=true,Height=3,Foreground=Paint(Jade),Background=Paint(Line)}.Space(0,14));
            return;
        }
        if(!HasSnapshot()){
            Add(Label("REPLAY   /   "+(busy?"GENERATING":"READY")),
                Para(busy?"The token picker will open when this reply finishes.":"Send a message, then choose a token to inspect.",16,Ink),
                Para("Generation keeps the selected profile’s Flash Attention and cache settings. Only the latest complete turn up to 4,096 tokens is available in memory.",13,Dim).Space(0,10),
                Para("Replay can show reasoning and prompt fragments. It runs a separate attention pass, so weights and rankings can differ from the original.",12,Gold).Space(0,10));
            TimingControls();return;
        }
        if(showReconstruction&&reconstructed.ValueKind==JsonValueKind.Object){
            RenderLens(reconstructed.At("trace"),false,true);return;
        }
        var sample=Txt("",12,Dim,false,Mono);
        var focus=Txt("",21,Accent,true,Mono);
        var strip=new WrapPanel();
        var scroll=new Slider{Minimum=0,Maximum=replayPieces.Length-1,TickFrequency=1,IsSnapToTickEnabled=true,Value=selectedStep};
        AutomationProperties.SetName(scroll,"Replay token position");
        void Pick(int pos){
            selectedStep=Math.Clamp(pos,0,replayPieces.Length-1);
            if(scroll.Value!=selectedStep){scroll.Value=selectedStep;return;}
            focus.Text=PrismPlot.Token(replayPieces[selectedStep]);
            sample.Text=$"{selectedStep+1:N0} / {replayPieces.Length:N0} tokens";
            strip.Children.Clear();
            int first=Math.Clamp(selectedStep-12,0,Math.Max(0,replayPieces.Length-25));
            for(int i=first;i<Math.Min(first+25,replayPieces.Length);i++){
                int n=i;
                var text=PrismPlot.Token(replayPieces[n]);
                bool on=n==selectedStep;
                var button=Btn(Txt(text,13,on?"#251912":Ink,on,Mono),()=>Pick(n),$"Token {n+1}   {text}",on?Accent:Card);
                button.Padding=new(6,5,6,5);button.MaxWidth=164;
                strip.Children.Add(button.Space(0,0,3,4));
            }
        }
        scroll.ValueChanged+=(_,_)=>Pick((int)scroll.Value);
        var track=new DockPanel();
        var prev=Small("\uE76B","Earlier token",()=>Pick(selectedStep-1));
        var next=Small("\uE76C","Later token",()=>Pick(selectedStep+1));
        DockPanel.SetDock(prev,Dock.Left);DockPanel.SetDock(next,Dock.Right);
        track.Children.Add(prev);track.Children.Add(next);track.Children.Add(scroll.Space(6,6,6));
        Pick(selectedStep);
        Add(Layer(Txt("ORIGINAL REPLY",12,Gold,false,Mono).Place(UI.Left),sample.Place(Right)).Space(0,16,0,7),
            focus,track,strip.Space(0,8),Label("STEPS TO REPLAY"));
        var options=new UniformGrid{Rows=1,Columns=3};
        void Span(int count){
            replaySpan=count;options.Children.Clear();
            foreach(int v in new[]{1,8,16}){
                var n=v;bool on=n==count;
                options.Children.Add(Btn(Txt(n.ToString(),13,on?Jade:Dim,on,Mono),()=>Span(n),"Replay span "+n,on?"#20362F":Rail));
            }
        }
        Span(replaySpan);
        var l=Input(replayLayer<0?"auto":replayLayer.ToString()).Size(64,32);
        var h=Input(replayHead.ToString()).Size(50,32);
        l.Padding=h.Padding=new(4,2,4,2);
        l.VerticalContentAlignment=h.VerticalContentAlignment=VerticalAlignment.Center;
        AutomationProperties.SetName(l,"Replay layer or auto");AutomationProperties.SetName(h,"First replay head");
        var run=Primary("Inspect selection",()=>{
            int layer=-1;
            if((!l.Text.Trim().Equals("auto",StringComparison.OrdinalIgnoreCase)&&(!int.TryParse(l.Text,out layer)||layer<0||layer>127))
               ||!int.TryParse(h.Text,out int head)||head<0||head>127){Flash("Use auto or a layer and head from 0 to 127.");return;}
            RequestReplay(layer,head);
        });
        AutomationProperties.SetName(run,"Inspect selection");
        Add(options,Row(Txt("Layer",12,Dim),l.Space(8),Txt("First head",12,Dim).Space(18),h.Space(8)).Space(0,12),run);
        Add(Entry("\uECA5","Map all layers at this token",()=>RequestReplay(-1,0,true)),
            Para("Atlas measures head concentration in a separate one-step replay. Extra reads can take several seconds.",12,Dim));
        if(dispatch.Items("steps").Length>0)Add(Entry("\uE9D9","Explore generation timing",()=>{passCursor=-1;pulseCache=false;OpenLab("Pulse");}));
        if(replayIssue!="")Add(Para(replayIssue,13,Accent).Space(0,9));
        if(reconstructed.ValueKind==JsonValueKind.Object)Add(Entry("\uE9D9","Last replay",()=>{showReconstruction=true;Inspector();}));
        Add(Para("Includes reasoning and control tokens. Replay uses the original token IDs in a separate context. It can differ from live inference.",12,Dim).Space(0,12));
    }
    void Ranking(StackPanel dest,JsonElement row){
        int rank=(int)row.N("rank");
        bool match=row.B("same");
        var best=PrismPlot.Token(row.S("best"));
        var title=Txt(match?"Original token ranked first":rank==1?"Original token tied for first":$"Original token ranked #{rank}",13,match?Jade:Gold,true);
        var scores=Txt(match?"Replay top   "+best:$"Replay top   {best}    ·    Gap {row.N("gap"):0.###} logits",12,Dim,false,Mono);
        dest.Children.Add(Box(Col(title,scores.Space(0,4)),Card,10,10).Space(0,12));
        dest.Children.Add(Para("Recomputed attention. Sampling or numerical changes can alter the ranking. The original answer is unchanged.",12,Dim).Space(0,7));
    }
}
