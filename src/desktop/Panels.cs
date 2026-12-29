using System.Windows.Controls.Primitives;
using System.Globalization;
namespace Aperture;

partial class Shell {
    StackPanel pane;
    int traceId,traceTotal,tracePage;
    bool restoreSide;
    void ClosePanel(){
        panelType="";panel.Child=null;panelCol.Width=new(0);
        if(restoreSide){sidebarCol.Width=new(254);restoreSide=false;}
        Resize();
    }
    void OpenPanel(string kind){
        if(kind==panelType){ClosePanel();return;}
        panelType=kind;panelCol.Width=new(352);
        if(ActualWidth<1110&&sidebarCol.Width.Value>0){restoreSide=true;sidebarCol.Width=new(0);}
        Resize();PanelBase(kind);
        var shift=new TranslateTransform();panel.RenderTransform=shift;
        shift.BeginAnimation(TranslateTransform.XProperty,new System.Windows.Media.Animation.DoubleAnimation(24,0,TimeSpan.FromMilliseconds(170)){
            EasingFunction=new System.Windows.Media.Animation.QuadraticEase{EasingMode=System.Windows.Media.Animation.EasingMode.EaseOut}});
        panel.BeginAnimation(OpacityProperty,new System.Windows.Media.Animation.DoubleAnimation(.3,1,TimeSpan.FromMilliseconds(140)));
        switch(kind){
            case "Settings": SettingsPage();break;
            case "Models":Models();break;
            case "Memory":worker.Send(new{op="memory"});break;
            case "Tools":Tools();break;
            case "Inspector":Inspector();break;
            case "Conversation":Options();break;
            case "Export":ExportPanel();break;
        }
    }
    void PanelBase(string name){
        pane=Col();
        var close=Small("\uE711","Close panel",ClosePanel);
        var head=Layer(Txt(name,19,Ink,true).Place(UI.Left),close.Place(Right));
        panel.Child=Rows("a *",head.Space(20,15,12,7),Scroll(pane).Space(20,0,14,15));
        pane.Margin=new(0,0,6,15);
    }
    void Add(params UIElement[] children){foreach(var c in children)pane.Children.Add(c);}
    Button Primary(string text,Action action)=>Btn(Txt(text,14,"#1B1410",true),action,null,Accent).Size(double.NaN,39).Space(0,16);
    CheckBox Toggle(string text,bool on,Action<bool> change=null){
        var box=new CheckBox{Content=Txt(text,13.5),IsChecked=on};
        AutomationProperties.SetName(box,text);
        box.Checked+=(_,_)=>change?.Invoke(true);
        box.Unchecked+=(_,_)=>change?.Invoke(false);
        return box;
    }
    static string Shorten(string text,int size)=>text.Length>size?text[..(size-1)]+"…":text;
    void Models(){
        PanelBase("Models");
        Add(Para("Choose a local checkpoint. Aperture reads its settings and fits them to this PC.",13));
        Add(Entry("\uE8E5","Open local GGUF…",OpenGguf).Space(0,10));
        Add(Para("Use Auto or Standard as your reference. Placement and draft settings can change output.",12,Sub).Space(0,6));
        if(lastError!="")Add(Para(lastError,13,Gold).Space(0,12));
        if(models.ValueKind!=JsonValueKind.Array)return;
        var present=models.EnumerateArray().Select(el=>el.ToString()).ToHashSet();
        var options=customOptions.ToDictionary(o=>o.S("key"));
        foreach(var (section,keys) in new[]{
            (Shorten(customName,34).ToUpperInvariant(),options.Keys.ToArray()),
            ("INKLING 2 MINI    /    NVFP4    ·    64K",new[]{"Standard","Sprint","Forecast","Rewrite","Echo"}),
            ("LOCAL CHECKPOINTS",new[]{"Qwen4","Qwen4 Stream+","Qwen4 Stream","Qwen4 Demand","Qwen4 Forecast","Qwen3.8","Qwen3.8 Fast","Qwen3.8 Edit","Qwen3.8 Focus","Qwen3.8 MTP","Qwen3-VL","Qwen3-VL Echo"}),
            ("INKLING    /    MORE PROFILES",new[]{"Balanced","Fast","Expert","DSpark"})}){
          if(!keys.Any(present.Contains))continue;
          Add(Label(section));
          foreach(var key in keys.Where(present.Contains)){
            var (name,info)=key switch{
                "Standard"=>("Standard","Reference settings"),
                "Forecast"=>("Forecast","Lab   ·   live expert predictions"),
                "Qwen4 Stream+"=>("Qwen 4   /   Stream+","Lab   ·   BF16   ·   filtered prefetch"),
                "Qwen4 Stream"=>("Qwen 4   /   Stream","Lab   ·   BF16   ·   hybrid I/O"),
                "Qwen4 Forecast"=>("Qwen 4   /   Forecast","Lab   ·   BF16   ·   8 GiB cache"),
                "Qwen3-VL Echo"=>("Qwen3-VL   /   Echo","Q6_K   ·   32K   ·   Text reuse"),
                "Qwen3.8 Edit"=>("Qwen3.8-27B   /   Edit","Lab   ·   reuse long revisions   ·   8K"),
                "Qwen3.8 Focus"=>("Qwen3.8-27B   /   Focus","Lab   ·   adaptive reuse   ·   8K"),
                "Qwen3.8 MTP"=>("Qwen3.8-27B   /   MTP","Lab   ·   native draft head   ·   8K"),
                "Qwen3.8 Fast"=>("Qwen3.8-27B   /   Fast","IQ4_XS   ·   8K   ·   full GPU"),
                "Sprint"=>("Sprint","Mixed work   ·   256 MiB cache"),
                "Rewrite"=>("Rewrite","Code edits   ·   prompt lookup"),
                "Echo"=>("Echo","Lab   ·   Sprint + prompt lookup"),
                "Fast"=>("Fast","128-token microbatch"),
                "Balanced"=>("Balanced","Direct decoding   ·   no draft"),
                "Expert"=>("Expert","Lab   ·   shared expert cache"),
                "Qwen4 Demand"=>("Qwen 4   /   Demand","Lab   ·   BF16   ·   8K"),
                "DSpark"=>("DSpark","Lab   ·   two-token drafts"),
                _ when options.TryGetValue(key,out var o)=>(o.S("title"),o.S("detail")+(o.B("recommended")?"   ·   default":"")),
                "Qwen4"=>("Qwen4-35B-A3B","BF16   ·   8K"),
                "Qwen3.8"=>("Qwen3.8-27B","IQ4_XS   ·   8K"),
                _=>("Qwen3-VL 8B Caption","Q6_K   ·   32K   ·   Text only")};
            var content=Col(Txt(name,14,Ink,true),Txt(info,11,key==selected?Accent:Dim,false,Mono).Space(0,5));
            var b=Btn(Layer(content,Icon(key==selected?"\uE73E":"\uE76C",14,key==selected?Accent:Sub).Place(Right)),()=>{
                if(!Safe()||loading)return;
                if(selected!=key||!ready){
                    loading=true;ready=false;selected=key;UpdateStatus();
                    worker.Send(new{op="load",profile=key});
                }
                ClosePanel();
            },null,key==selected?"#342620":Surface);
            AutomationProperties.SetAutomationId(b,"Model_"+key);
            AutomationProperties.SetName(b,name+" "+info);
            b.HorizontalContentAlignment=Wide;b.Height=55;b.Padding=new(13,5,13,5);b.IsEnabled=!busy&&!loading;
            Add(b.Space(0,5));
          }
        }
        Add(Label("PERFORMANCE"),Para("Edit stores intermediate prompt states to speed up revisions of long files. Allow about 2 GiB of additional free system RAM. Throughput and wording can vary. Select Fast to switch back. Forecast compares guesses with real routes in Inspector → Field. Qwen3.8 Fast and MTP need about 15 GiB free. MTP verifies drafts with the full model. Both can change wording. Qwen3-VL Echo reuses repeated text for drafts. The target model checks each proposal. Wording can still vary. Stream+ adds four background readers for mapped weights. Performance depends on disk and memory pressure. Stream fills the GPU cache with direct reads and then reuses mapped weights. Demand loads Qwen 4 weights as needed. Expert shares reused weights on Inkling. DSpark needs almost all 16 GB of VRAM. If memory runs low, try Standard.",13),
            Para("Switching models keeps your chat history. Start a new chat for a fresh context.",13).Space(0,12));
    }
    void SettingsPage(){
        Add(Label("MODEL LIBRARY"),Para(modelFolder,13),Entry("\uE8B7","Change models folder…",ChooseFolder),
            Label("APERTURE LAB   /   1.4.2 PREVIEW"),Para("© 2026 @Clawdrave",13),
            Entry("\uE71B","Apache 2.0  ·  License",()=>Process.Start(new ProcessStartInfo("https://www.apache.org/licenses/LICENSE-2.0"){UseShellExecute=true})),
            Entry("\uE8A5","Third-party notices",()=>Process.Start(new ProcessStartInfo(Path.Combine(AppContext.BaseDirectory,"THIRD-PARTY-NOTICES.txt")){UseShellExecute=true})));
        Add(Label("GENERATION"));
        TextBox Field(string name,string k){
            var box=Input(cfg.S(k));AutomationProperties.SetName(box,name);box.Width=85;
            Add(Layer(Txt(name,13).Place(UI.Left),box.Place(Right)).Space(0,3,0,4));return box;
        }
        var temperature=Field("Temperature  ·  0–2","temperature");
        var limit=Field("Reply tokens  ·  64–32,768","max_tokens");
        var recall=Field("Memories per turn  ·  0–8","recall_k");
        var keep=Field("Recent share  ·  0.2–0.8","keep_recent_ratio");
        var ctx=Field("Context size  ·  0 = auto","context_override");
        Add(Para("Models you open reload with this size. Larger sizes need more memory. Built-in presets can only be lowered.",12,Sub));
        var summarize=Toggle("Summarize older messages",cfg.B("auto_summarize"));
        var record=Toggle("Record token scores",cfg.B("record_tokens"));
        var speak=Toggle("Read replies aloud",cfg.B("speak_replies"));
        var prefetch=Toggle("Prefetch predicted experts",cfg.B("forecast_prefetch"));
        var capture=Toggle("Collect expert IDs on next load",cfg.B("record_routes"));
        var pause=Toggle("Pause cavity during generation",cfg.B("pause_visualization_while_generating"));
        var reuse=Toggle("Keep long prompts between loads",cfg.B("save_prompts"));
        var motion=Toggle("Animate the home screen",!flux.Quiet);
        var parallel=Toggle("Read independent files together",cfg.B("parallel_reads"));
        var dedup=Toggle("Reference identical tool results",cfg.B("compact_duplicates"));
        Add(summarize,record,Para("Recordings can include reasoning and tool arguments. Stored locally with the chat.",12,Sub),
            reuse,Para("Long chats reopen without being read again. Files can reach several gigabytes. Turning this off deletes them.",12,Sub),
            Label("WORKSPACE"),parallel,dedup,Para("When context is full, identical results can point to the first copy. The saved chat stays intact.",12,Sub),
            Label("DESKTOP"),speak,pause,motion,capture,prefetch,
            Para("Forecast only. Hints may increase memory traffic. Switch profiles and back to apply.",12,Sub),
            Para("Cache profiles collect router IDs. Forecast also logs sampled predictions in decoder.log. Changes take effect on reload.",12,Sub));
        Add(Primary("Save changes",()=>Try(()=>{
            if(!Safe())return;
            var temp=double.Parse(temperature.Text,CultureInfo.InvariantCulture);
            var max=int.Parse(limit.Text);var count=int.Parse(recall.Text);var share=double.Parse(keep.Text,CultureInfo.InvariantCulture);
            var contextValue=int.Parse(ctx.Text);
            if(!double.IsFinite(temp)||!double.IsFinite(share)||temp<0||temp>2||count<0||count>8||max<64||max>32768||share<.2||share>.8||contextValue<0||contextValue>1048576)
                throw new Exception("Check the ranges shown in Settings.");
            worker.Send(new{op="settings",values=new{temperature=temp,max_tokens=max,recall_k=count,keep_recent_ratio=share,context_override=contextValue,
                parallel_reads=parallel.IsChecked,compact_duplicates=dedup.IsChecked,auto_summarize=summarize.IsChecked,record_tokens=record.IsChecked,record_routes=capture.IsChecked,forecast_prefetch=prefetch.IsChecked,save_prompts=reuse.IsChecked,speak_replies=speak.IsChecked,pause_visualization_while_generating=pause.IsChecked}});
            flux.Quiet=motion.IsChecked!=true;
            File.WriteAllText(Path.Combine(Worker.Home,"motion.txt"),flux.Quiet?"off":"on");
            ClosePanel();Flash("Settings saved");
        })),Label("SHORTCUTS"),Para("Ctrl N    New chat\nCtrl K    Search chats\nCtrl O    Attach files\nCtrl I      Inspector\nShift Enter    New line\nCtrl Enter    Queue a follow-up\nCtrl Shift Enter    Guide the next tool round\nEsc    Stop or dismiss",13));
    }
    JsonElement checkpoint;
    void Tools(){
        var paths=checkpoint.Items("paths");
        if(paths.Length>0){
            var key=checkpoint.S("key");
            Add(Label("LAST EDIT TURN   /   LOCAL CHECKPOINT"),Para("Choose files to restore. Files created in this turn will be removed. Shell changes are excluded.",13,Gold));
            var picks=new List<(CheckBox box,string name)>();
            foreach(var p in paths){
                string name=p.S("path");var check=Toggle((p.B("created")?"Remove  ·  ":"Restore  ·  ")+name,true);
                Add(check);picks.Add((check,name));
            }
            Add(Entry("\uE7A7","Undo selected edits",()=>{
                var selectedPaths=picks.Where(i=>i.box.IsChecked==true).Select(i=>i.name).ToArray();
                if(Safe()&&selectedPaths.Length>0&&Confirm("Undo the selected workspace changes?\n\n"+string.Join("\n",selectedPaths)))worker.Send(new{op="rollback",key,paths=selectedPaths});
            }).Space(0,5,0,16));
        }
        Add(Label("ON-DEMAND INSTRUCTIONS"),Entry("\uE8A5","Load a Markdown skill…",()=>{
            if(!Safe())return;
            var picker=new OpenFileDialog{Title="Choose a trusted Markdown skill",Filter="Markdown|*.md"};
            if(Directory.Exists(cfg.S("workspace")))picker.InitialDirectory=cfg.S("workspace");
            if(picker.ShowDialog(this)!=true)return;
            Try(()=>{
                var file=new FileInfo(picker.FileName);
                if(file.Length>32768)throw new IOException("Choose instructions under 32 KiB.");
                var text=File.ReadAllText(file.FullName);
                if(!Confirm("Insert this file as editable instructions for the next message? Review the text before sending.\n\n"+file.Name))return;
                prompt.Text+= (prompt.Text==""?"":"\n\n")+text+"\n\n";ClosePanel();prompt.Focus();prompt.CaretIndex=prompt.Text.Length;
            });
        }),Para("Inserts editable text once. Loading a skill never executes code or changes permissions.",12,Dim));
        var option=Toggle("Enable workspace tools",cfg.S("tools_mode")!="off");
        var auto=Toggle("Allow edits without approval",cfg.S("tools_mode")=="auto-edits");
        Add(option,auto,Para("Commands still require approval. Only enable tools for a workspace you trust.",13),Label("WORKSPACE"));
        var path=Input(cfg.S("workspace"));Add(path,Btn("Choose folder…",()=>{
            var f=new OpenFolderDialog();if(f.ShowDialog(this)==true)path.Text=f.FolderName;
        },null,Card).Space(0,8),Label("TOOL GROUPS"));
        var checks=new Dictionary<string,CheckBox>();
        foreach(var (group,name) in new[]{("files","Read and edit files"),("git","Git history and diffs"),("memory","Memory and notes"),("shell","Shell commands")}){
            var check=Toggle(name,cfg.Items("tool_groups").Any(e=>e.ToString()==group));checks[group]=check;Add(check);
        }
        Add(Primary("Apply permissions",()=>{
            if(!Safe())return;
            var ws=path.Text.Trim();
            if(ws.Length>0&&!Directory.Exists(ws)){Flash("Choose an existing folder.");return;}
            var groups=checks.Where(e=>e.Value.IsChecked==true).Select(e=>e.Key).ToArray();
            worker.Send(new{op="settings",values=new{tools_mode=option.IsChecked!=true?"off":auto.IsChecked==true?"auto-edits":"supervised",
                workspace=ws,tool_groups=groups}});
            ClosePanel();
        }));
    }
    bool Confirm(string msg)=>MessageBox.Show(this,msg,"Aperture",MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No)==MessageBoxResult.Yes;
    void Options(){
        Add(Label("TITLE"));var name=Input(title.Text);Add(name,Primary("Rename",()=>{
            if(!Safe()||name.Text.Trim()=="")return;
            title.Text=name.Text.Trim();worker.Send(new{op="rename",sid,title=title.Text});ClosePanel();
        }),Label("EXPORT"));
        ExportOptions();
        Add(Entry("\uE8C8","Branch this chat",()=>{if(Safe())worker.Send(new{op="branch",sid});}),
            Rule().Space(0,20,0,12),Entry("\uE74D","Delete chat",()=>{
                if(Safe()&&Confirm("Delete this chat and its token recordings?"))worker.Send(new{op="delete",sid});
            },"",Accent));
    }
    void ExportOptions(){
        foreach(var (kind,label,detail) in new[]{("txt","Visible transcript","TXT"),("md","With tools and summary","MD"),("json","Private backup + tokens","JSON")})
            Add(Entry("\uE896",label,()=>{if(Safe())worker.Send(new{op="export",sid,format=kind});},detail));
        Add(Para("Review text before sharing. Private backups also include notes, recalled context, reasoning and file excerpts.",12,Sub).Space(0,8,0,10));
    }
    void ExportPanel(){
        if(!string.IsNullOrEmpty(sid)){
            Add(Label("CURRENT CHAT"),Para(title.Text,15,Ink).Space(0,0,0,8));
            ExportOptions();
        }else Add(Para("Open a chat to export its transcript or private backup.",14));
        Add(Label("LIBRARY"),
            Entry("\uE896","Back up all chats",SaveLibrary,"ZIP"),
            Para("Includes archived chats, recorded scores, reasoning and file excerpts. Keep the ZIP private. Extract a chat JSON to import it. Notes and saved replay windows are separate.",12,Dim).Space(0,5,0,9),
            Entry("\uE896","Save notes and memories",()=>worker.Send(new{op="export",format="memory"}),"JSON"),
            Para("Contains personal notes, active memories and the current project brief. Keep this file private.",12,Sub).Space(0,7),
            Entry("\uE8E5","Import chat backup",Import).Space(0,14));
    }
    void MemoryPanel(JsonElement ev){
        if(panelType!="Memory")return;
        PanelBase("Memory");Add(Para("Notes are included at the start of new chats. Separate entries with a blank line.",13));
        foreach(var (key,title,cap) in new[]{("user","ABOUT YOU",500),("memory","STANDING NOTES",900)}){
            var box=Input(ev.S(key),true);box.Height=87;
            Add(Label(title+"   /   "+cap),box,Btn("Save note",()=>worker.Send(new{op="note",target=key,text=box.Text}),null,Card).Space(0,8));
        }
        if(ev.S("project")!=""){
            var brief=Input(ev.S("brief"),true);brief.Height=105;brief.MaxLength=1600;
            Add(Label("PROJECT BRIEF   /   1,600"),Para(ev.S("workspace"),12,Gold),brief,
                Para("Only new chats in this folder receive this brief. Earlier chats keep their original copy. Saved memories are global.",12,Sub),
                Btn("Save project brief",()=>worker.Send(new{op="brief",key=ev.S("project"),text=brief.Text}),null,Card).Space(0,7));
        }else Add(Para("Select a workspace in Tools to pin a project brief for new chats.",12,Sub).Space(0,10));
        var input=Input("",true);input.Height=70;
        Add(Label("SAVED MEMORIES   /   "+ev.Items("rows").Length),input,Primary("Add memory",()=>{
            if(input.Text.Trim()!="")worker.Send(new{op="save",text=input.Text});
        }));
        if(ev.B("can_restore"))Add(Entry("\uE7A7","Undo last removal",()=>worker.Send(new{op="undo_forget"})));
        foreach(var r in ev.Items("rows")){
            var b=Small("\uE74D","Forget memory",()=>{
                if(Confirm("Remove from recall? The record stays on disk. You can undo the last removal until Aperture closes."))worker.Send(new{op="forget",id=(int)r.N("id")});
            });
            Add(Box(Col(Layer(Txt(r.S("kind"),12,Gold).Place(UI.Left),b.Place(Right)),Para(r.S("content"),13)),Surface,9,10).Space(0,9));
        }
    }
    void Inspector(){
        if(forking)return;
        if(inspectorMode=="Lab"){panelCol.Width=new(Math.Clamp(ActualWidth-490,354,504));Resize();PanelBase("Inspector");Tabs();LabPanel();return;}
        if(inspectorMode!="Lens"){panelCol.Width=new(352);Resize();}
        if(inspectorMode=="Lens"){PanelBase("Inspector");Tabs();LensPanel();return;}
        PanelBase("Inspector");Tabs();
        if(inspectorMode=="Tune"){Tuner();return;}
        if(inspectorMode=="Speed"){Performance();return;}
        if(inspectorMode=="Tokens"){
        if(traces.Count>0){var (mid,total)=traces[^1];ShowTrace(mid,total);return;}
        Add(Label("TOKEN RECORDING"),Toggle("Record next replies",cfg.B("record_tokens"),value=>{if(Safe())worker.Send(new{op="settings",values=new{record_tokens=value}});else Inspector();}),
            Para("Select Inspect below a recorded answer to explore probabilities, bytes, and up to five candidates per token. May include reasoning and tool data.",13));
        return;
        }
        FieldPanel();
    }
    void UpdateField(){if(panelType=="Inspector"&&inspectorMode=="Field")RefreshOrbit();}
    FrameworkElement Metric(string label,string value)=>Layer(Txt(label,13,Dim).Place(UI.Left),Txt(value,13,Ink,false,Mono).Place(Right)).Space(0,4,0,4);
    void ShowTrace(int mid,int total){
        if(panelType!="Inspector"){panelType="Inspector";panelCol.Width=new(352);if(ActualWidth<1110&&sidebarCol.Width.Value>0){restoreSide=true;sidebarCol.Width=new(0);}Resize();}
        inspectorMode="Tokens";panelCol.Width=new(352);Resize();PanelBase("Inspector");Tabs();traceId=mid;traceTotal=total;
        Add(Para("Loading recorded probabilities…",13));
        worker.Send(new{op="trace",sid,mid});
    }
    static string Piece(JsonElement r)=>r.S("token") is string s&&s!=""?s.Replace(" ","·").Replace("\n","↵").Replace("\t","⇥"):"ID "+r.S("id","?");
    static double Prob(JsonElement r)=>r.At("logprob").ValueKind==JsonValueKind.Number?Math.Exp(r.N("logprob")):-1;
    static string Percent(double p)=>p<0?"—":p<.0001?"<0.01%":$"{100*p:0.##}%";
    void RenderTrace(JsonElement tr){
        PanelBase("Inspector");Tabs();var rows=tr.Items("records");if(rows.Length==0)return;
        var tokenStrip=new WrapPanel();
        var strip=Scroll(tokenStrip);strip.MaxHeight=136;
        var details=Col();
        var pos=Txt("",12,Dim,false,Mono);
        var slider=new Slider{Minimum=1,Maximum=rows.Length,IsSnapToTickEnabled=true,TickFrequency=1,Margin=new(0,8,0,12)};
        int index=-1;tracePage=-1;
        TraceRibbon ribbon=null;
        Button prev=null,next=null;prev=Small("\uE76B","Previous token",()=>Choose(index-1));
        next=Small("\uE76C","Next token",()=>Choose(index+1));
        int lowest=Enumerable.Range(0,rows.Length).MinBy(i=>rows[i].N("logprob",1));
        var traceLabel=Txt("",12,Dim,false,Mono);

        ribbon=new TraceRibbon(rows,traceLabel,i=>Choose(i));
        void Choose(int i){
            if(i<0||i>=rows.Length||i==index)return;
            index=i;slider.Value=i+1;ribbon.FocusScore(i);
            pos.Text=$"{i+1:N0} / {rows.Length:N0}";
            prev.IsEnabled=i>0;next.IsEnabled=i<rows.Length-1;
            int first=i-i%72;
            if(tracePage!=first){
                tokenStrip.Children.Clear();tracePage=first;
                for(int j=first;j<Math.Min(first+72,rows.Length);j++){
                    int k=j;double p=Prob(rows[k]);
                    var token=Txt(Piece(rows[k]),12,p<0?Dim:p>=.8?Jade:p>=.3?Gold:"#FF9985",false,Mono);
                    var b=Btn(token,()=>Choose(k),$"#{k+1}   {Percent(p)}",p<0?Card:p>=.8?"#1E352D":p>=.3?"#3D2D1C":"#402327");
                    b.Padding=new(4,3,4,3);b.MaxWidth=247;b.Margin=new(1);b.BorderThickness=new(1);
                    tokenStrip.Children.Add(b);
                }
            }
            foreach(Button b in tokenStrip.Children)b.BorderBrush=Brushes.Transparent;
            var selectedButton=(Button)tokenStrip.Children[i-first];selectedButton.BorderBrush=Paint(Ink);
            Dispatcher.BeginInvoke(DispatcherPriority.Loaded,()=>{if(selectedButton.IsVisible)selectedButton.BringIntoView();});
            var r=rows[i];var top=r.Items("top");var prob=Prob(r);
            int rank=Array.FindIndex(top,a=>a.S("id")!=""&&r.S("id")!=""?a.S("id")==r.S("id"):
                a.S("token")==r.S("token")&&a.S("bytes")!=""&&a.S("bytes")==r.S("bytes"));
            var hex=string.Join(" ",r.Items("bytes").Select(b=>b.GetInt32().ToString("X2")));
            double entropy=TraceRibbon.Floor(r);
            details.Children.Clear();
            if(r.At("attention").Items("heads").Length>0)
                details.Children.Add(Entry("\uE9D9","Inspect attention arcs",()=>{preferredIndex=i;viewMid=traceId;inspectorMode="Lens";Inspector();}));
            if(prismReplay&&r.S("channel")=="content")Candidates(details,r,i,true);
            details.Children.Add(Col(Label("SELECTED   /   "+r.S("channel").ToUpperInvariant()),Txt(Piece(r),20,Ink,true,Mono),
                Metric("Probability",Percent(prob)),Metric("Token ID",r.S("id","—")),
                Metric("Listed rank",rank<0?"—":(rank+1).ToString()),Metric("Surprisal",prob<0?"—":$"{Math.Abs(r.N("logprob"))/Math.Log(2):0.00} bits"),
                Metric("Entropy floor",entropy>=0?$"{entropy:0.00} bits":"—"),
                Metric("Score received",Figure(r,"received_ms","N0"," ms")),
                Para("HEX   "+(hex==""?"—":hex),12,Dim),Label("TOP CANDIDATES")));
            for(int j=0;j<top.Length;j++){
                var c=top[j];var p=Prob(c);
                var bar=Box(null,j==rank?Accent:"#777780",3);bar.Width=Math.Max(0,p)*265;bar.HorizontalAlignment=UI.Left;
                details.Children.Add(Col(Layer(Txt(Piece(c),13,j==rank?Accent:Ink,false,Mono).Space(0,0,75),Txt(Percent(p),12,Dim,false,Mono).Place(Right)),
                    Layer(Box(null,Line,3),bar).Size(double.NaN,4).Space(0,6,0,10)));
            }
        }
        var events=Col();
        var signals=tr.At("signals");
        var repeats=signals.Items("repeats");
        if(signals.At("slowest").ValueKind==JsonValueKind.Number){
            int lag=(int)signals.N("slowest");
            if(lag>0&&lag<rows.Length){
                var gap=rows[lag].N("received_ms")-rows[lag-1].N("received_ms");
                events.Children.Add(Entry("\uE916","Longest arrival gap",()=>Choose(lag),$"{gap:N1} ms"));
            }
        }
        if(repeats.Length>0){
            var repeat=Entry("\uE8AB","Next repeated run",()=>{
                var found=repeats.FirstOrDefault(x=>x.N("start")>index);
                if(found.ValueKind!=JsonValueKind.Object)found=repeats[0];
                Choose((int)found.N("start"));
                Flash($"First seen at #{1+found.N("first")}   ·   {found.N("end")-found.N("start")} repeated tokens");
            },$"{repeats.Length} runs");
            events.Children.Add(repeat);
            events.Children.Add(Para("Exact sequences of 8 or more recorded tokens within the same channel. Repetition may be intentional.",12,Dim));
        }
        Add(Para(tr.S("model")+"   /   "+rows.Length+" scores for "+traceTotal+" tokens",13),
            Label("UNCERTAINTY   /   ENTROPY FLOOR"),ribbon.Space(0,4,0,6),traceLabel,
            Para("Drag to explore. Taller bars show more uncertainty. The strip below shows the chosen token’s probability.",12,Sub).Space(0,4),
            Layer(prev.Place(UI.Left),pos.Place(Mid),next.Place(Right)).Space(0,9),slider,strip,
            Para("Green ≥80%   ·   Amber ≥30%   ·   Red <30%",12,Sub).Space(0,8),
            events,Btn("Lowest probability",()=>Choose(lowest),null,Card).Space(0,8),
            Btn("Highest uncertainty",()=>Choose(ribbon.Peak),null,Card).Space(0,2,0,10),details,
            Para("Unlisted candidates count as one group. Timing measures arrival since the request began. Scores can arrive together.",12,Sub),
            Primary("Export token JSON",()=>SaveText(JsonSerializer.Serialize(tr),"Aperture tokens.json")));
        slider.ValueChanged+=(_,_)=>Choose((int)slider.Value-1);
        // Start at the most informative scored answer token, with a reasoning
        // fallback for a generation that ended before the final channel.
        int start=Enumerable.Range(0,rows.Length).Where(i=>rows[i].S("channel")=="content"&&Prob(rows[i])>=0)
            .OrderBy(i=>rows[i].N("logprob")).DefaultIfEmpty(lowest).First();
        Choose(start);
    }
}


