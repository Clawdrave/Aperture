using System.Windows.Controls.Primitives;
namespace Aperture;

partial class Shell {
    string labPage="Pulse";
    int compareA,compareB;
    JsonElement labRows,comparison;
    void OpenLab(string page){
        labPage=page;inspectorMode="Lab";
        if(page is "Compare" or "Branches")worker.Send(new{op="lab_list"});
        if(panelType=="Inspector")Inspector();else OpenPanel("Inspector");
    }
    void LabPanel(){
        var modes=new UniformGrid{Rows=1,Columns=5};
        foreach(string p in new[]{"Pulse","Bench","Compare","Branches","Library"}){
            bool on=p==labPage;
            var b=Btn(Txt(p,12,on?Jade:Dim,on),()=>OpenLab(p),p+" tab",on?"#20362F":Rail);
            b.Padding=new(1,7,1,7);modes.Children.Add(b);
        }
        Add(modes.Space(0,0,0,5));
        if(labPage=="Pulse")Pulse();
        if(labPage=="Bench")BenchView();
        if(labPage=="Compare")CompareView();
        if(labPage=="Branches")Branches();
        if(labPage=="Library")WindowLibrary();
    }
    void Pulse(){
        var events=dispatch.Items("events");
        var steps=dispatch.Items("steps");
        if(!HasSnapshot()||steps.Length==0){
            Add(Label("PULSE   /   GENERATION"),Para("Follow each step of a reply.",19,Ink),
                Para(dispatch.S("issue","In Lens, choose Replay and send a short message. Return here for pass timing. Sprint and Echo can also record expert lookups."),13).Space(0,10),
                Entry("\uE9D9","Open Lens",()=>InspectTab("Lens")));
            TimingControls();return;
        }
        if(instanceInfo.B("fence"))Add(Para("Upload waits enabled. Timing includes extra synchronization.",12,Gold));
        if(events.Length>0){
            var views=new UniformGrid{Columns=2,Rows=1};
            foreach(var v in new[]{"Pass timing","Expert cache"}){
                bool isCache=v=="Expert cache",on=isCache==pulseCache;
                views.Children.Add(Btn(Txt(v,12,on?Ink:Dim,on),()=>{pulseCache=isCache;Inspector();},v,on?Card:Ground));
            }
            Add(views.Space(0,0,0,9));
        }
        if(!pulseCache||events.Length==0){TimingView(steps,events);return;}
        double hits=events.Sum(e=>e.N("hits")),cpu=events.Sum(e=>e.N("cpu")),fills=events.Sum(e=>e.N("fills"));
        var chart=new CacheOrbit(events);
        var results=Col();
        if(shadow.ValueKind==JsonValueKind.Object){
            results.Children.Add(Label("SIMULATION   /   HITS   ·   UPLOADS   ·   HOST"));
            foreach(var row in shadow.Items("rows")){
                results.Children.Add(Metric($"{row.N("slots")}  /  {row.S("policy")}",$"{row.N("hits")/row.N("n"):P1}   ·   {row.N("uploads")}   ·   {row.N("host")}"));
            }
            results.Children.Add(Para("Cold slots per layer. Retry admits repeat misses. Strict favors frequent reuse in the last 32 visits. Only batch-one lookups are replayed. These are modeled counts, not predicted speed.",12,Dim));
        }
        var readout=Col();
        var slider=new Slider{Minimum=0,Maximum=events.Length-1,TickFrequency=1,IsSnapToTickEnabled=true};
        AutomationProperties.SetName(slider,"Cache lookup");
        void Choose(int i){
            if(slider.Value!=i){slider.Value=i;return;}
            cacheCursor=i;
            chart.Set(i);var r=events[i];
            readout.Children.Clear();
            readout.Children.Add(Metric($"L{r.N("layer")}   ·   batch {r.N("batch")}",$"+{r.N("offset")/1000:N2} ms"));
            int index=i+(int)dispatch.At("summary").N("first_event");
            int pass=Array.FindIndex(steps,s=>s.N("from")<=index&&index<s.N("until"));
            if(pass>=0){
                passCursor=pass;
                var step=steps[pass];
                int first=(int)step.N("token"),count=(int)step.N("count");
                string token=count>0?$"Token {first+1}  {PrismPlot.Token(replayPieces[first])}"+(count>1?$"  +{count-1}":""):"No token emitted";
                readout.Children.Add(Metric($"Pass {pass+1+dispatch.At("summary").N("first_pass")}",token.Length>26?token[..25]+"…":token));
            }
            if(r.N("fence",-1)>=0)readout.Children.Add(Metric("Extra backend wait",$"{r.N("fence")} µs"));
            var ids=r.Items("states");
            if(ids.Length>0){
                var line=new WrapPanel();
                foreach(var id in ids){
                    int kind=id[1].GetInt32();
                    var chip=Txt(id[0].GetInt32().ToString("D2"),13,kind==0?Jade:kind==1?Accent:"#7CAFF4",true,Mono);
                    chip.ToolTip=kind==0?"GPU cache hit":kind==1?"Upload submitted":"CPU assignment";
                    line.Children.Add(Box(chip,Card,6,6).Space(0,4,6,3));
                }
                readout.Children.Add(line);
            }
            readout.Children.Add(Para($"Route wait {r.N("wait"):N0} µs   ·   Plan {r.N("plan"):N0} µs   ·   Submit {r.N("submit"):N0} µs",12,Dim));
            readout.Children.Add(Para($"{r.N("hits")} hits   ·   {r.N("cpu")} CPU   ·   {r.N("fills")} uploads   /   {r.N("bytes")/1048576:0.00} MiB",12,Dim));
        }
        chart.Pick=Choose;slider.ValueChanged+=(_,_)=>Choose((int)slider.Value);
        var single=Array.FindLastIndex(events,e=>e.N("batch")==1);
        Choose(cacheCursor>=0?cacheCursor:single>=0?single:events.Length-1);
        Add(Label($"OBSERVED   /   {events.Length:N0} OF {dispatch.N("total"):N0} LOOKUPS"),
            Layer(Txt($"{hits/Math.Max(1,hits+cpu+fills):P1} hits",19,Ink,true).Place(UI.Left),
                Txt($"{events.Sum(e=>e.N("bytes"))/1048576:N1} MiB sent",13,Accent,false,Mono).Place(Right)),
            Box(chart,Rail,12,4).Space(0,9),slider,
            Row(Txt("●  Hit",12,Jade),Txt("●  Upload",12,Accent).Space(16),Txt("●  CPU",12,"#7CAFF4").Space(16)),
            readout.Space(0,8),
            Entry("\uE9D9","Jump to longest host wait",()=>Choose(Enumerable.Range(0,events.Length).MaxBy(i=>events[i].N("wait")))),
            Para("Each ring shows the latest lookup for one layer at the cursor. Batch lookups show totals only. The bars plot host time per dispatch, with wait in mint, planning in gold and submission in copper. Extra backend waits are listed separately. Device transfer time and physical reads are unmeasured.",12,Sub),
            Entry("\uE9D9","Simulate cache sizes",()=>worker.Send(new{op="budget",sid,mid=replayMid})),results,
            Entry("\uE896","Export dispatch measurements",()=>SaveText(dispatch.GetRawText(),"Aperture cache events.json")));
    }
    void ResearchControls(StackPanel host,JsonElement row,JsonElement head,bool offline){
        var attention=row.At("attention");
        var grid=attention.Items("atlas");
        if(grid.Length is >0 and <=512&&grid.All(g=>g.Items("scores").Length is >0 and <=512)){
            var atlas=new HeadAtlas(grid);
            var caption=Txt("",12,Gold,false,Mono);
            atlas.Hint=s=>caption.Text=s;
            var rings=new LayerRings(grid);
            atlas.MoveCursor=rings.Select;
            rings.SelectCell=atlas.Select;
            rings.Activate=atlas.Activate;
            if(!offline)atlas.Inspect=(l,h)=>{replaySpan=1;RequestReplay(l,h);};
            atlas.Select((int)head.N("head"),Math.Max(0,Array.FindIndex(grid,g=>g.N("layer")==attention.N("layer"))));
            void Layout(bool orbit){
                preferRings=orbit;rings.Visibility=orbit?On:Gone;atlas.Visibility=orbit?Gone:On;
            }
            Layout(preferRings);
            host.Children.Add(Label($"CONCENTRATION   /   {grid.Length} LAYERS"));
            host.Children.Add(Toggle("Layer rings",preferRings,Layout));
            host.Children.Add(rings);
            host.Children.Add(atlas);
            host.Children.Add(caption.Space(0,6));
            host.Children.Add(Para("Layers run from inside out. Heads run clockwise from the top. Brighter points mean more concentrated attention, excluding sink mass. "+(offline?"Read-only recording.":"Select a head to replay its arcs."),12,Dim));
        }else if(!offline)host.Children.Add(Entry("\uECA5","Head atlas for this step",()=>RequestReplay(-1,0,true)));
        if(offline)return;
        var change=row.At("intervention");
        if(change.ValueKind==JsonValueKind.Object){
            double before=row.N("logp"),after=change.N("logp");
            host.Children.Add(Box(Col(Txt($"Without key #{change.N("removed")+1}",13,Gold,true),
                Para($"Original token probability   {Math.Exp(before):P4} → {Math.Exp(after):P4}",13,Ink),
                Para($"Change in log probability   {after-before:G4} nats",12,Dim)),Card,8,10).Space(0,8));
        }
        var choices=new WrapPanel();
        foreach(var k in head.Items("keys").Where(k=>k.N("source")>0&&k.N("source")<7&&k.N("i")>0&&k.N("i")<attention.N("prompt_n")-1)){
            int key=(int)k.N("i");
            var token=PrismPlot.Token(k.S("text"));
            var button=Btn(Txt(token,12,Ink,false,Mono),()=>RequestReplay((int)attention.N("layer"),(int)head.N("head"),false,key),
                $"Remove key #{key+1} · {MassRiver.Names[(int)k.N("source")]}",Card);
            button.MaxWidth=145;choices.Children.Add(button.Space(0,4,5,1));
        }
        if(choices.Children.Count>0){
            host.Children.Add(Label("REMOVE ONE KEY   /   EXPERIMENT"));
            host.Children.Add(Para("Select a prompt token to measure how its removal changes the original token’s probability. Positions shift. This is a separate replay, not a causal explanation.",12,Dim));
            host.Children.Add(choices);
        }
    }
    string LibraryPath=>Path.Combine(Worker.Home,"Recordings");
    void SaveWindow(JsonElement[] rows){
        if(!Confirm("Save this window locally? It can contain prompt fragments and reasoning. Deleting the chat will not remove this separate recording."))return;
        try{
            Directory.CreateDirectory(LibraryPath);
            var name=$"{DateTime.Now:yyyy-MM-dd   HH-mm-ss}   {Guid.NewGuid().ToString("N")[..6]}.json";
            using var file=new FileStream(Path.Combine(LibraryPath,name),FileMode.CreateNew);
            JsonSerializer.Serialize(file,new{format="aperture.window.1",profile=selected,records=rows});
            Flash("Saved in Lab → Library");
        }catch(Exception e){Flash(e.Message);}
    }
    void WindowLibrary(){
        Add(Label("PRIVATE RECORDINGS"),Para("Saved replay windows can include reasoning and prompt text. They stay on this PC until you remove them.",13,Dim));
        if(!Directory.Exists(LibraryPath)||!Directory.EnumerateFiles(LibraryPath,"*.json").Any()){
            Add(Para("Inspect a reply in Replay and choose Save to private library.",14,Ink).Space(0,12));return;
        }
        foreach(var file in Directory.EnumerateFiles(LibraryPath,"*.json").OrderDescending().Take(120)){
            var name=Path.GetFileNameWithoutExtension(file);
            Add(Row(Entry("\uE768",name,()=>{
                try{
                    if(!Safe()||new FileInfo(file).Length>8*1024*1024)throw new InvalidDataException();
                    var tr=JsonSerializer.Deserialize<JsonElement>(File.ReadAllBytes(file));
                    if(tr.S("format")!="aperture.window.1"||tr.Items("records").Length is <1 or >16)throw new InvalidDataException();
                    selectedHead=0;RenderLens(tr,false,true,true);
                }catch(Exception){Flash("Unable to open this recording.");}
            }),Small("\uE74D","Delete saved window",()=>{
                if(Confirm("Permanently delete this recording?"))try{File.Delete(file);WindowLibraryRefresh();}catch(Exception e){Flash(e.Message);}
            })));
        }
    }
    void WindowLibraryRefresh()=>OpenLab("Library");
    void Branches(){
        var entries=labRows.Items("rows");
        var branch=entries.Where(e=>e.N("parent")>0).ToArray();
        Add(Label("BRANCHES   /   RECENT REPLIES"),Para("Open a reply or compare it with its parent in mint and its root in gold. Only verified links in the latest 120 replies appear.",13,Dim));
        if(branch.Length==0)Add(Para("Use Pause & inspect in Live or Microscope, then choose a candidate token to start a branch.",14,Ink).Space(0,12));
        var children=branch.ToLookup(x=>(int)x.N("parent"));
        var seen=new HashSet<int>();
        void Node(JsonElement item,int root,int depth){
            int id=(int)item.N("mid"),parent=(int)item.N("parent");
            if(!seen.Add(id))return;
            var column=Col();
            var name=depth==0?item.S("title"):item.S("preview");
            if(name.Length>32)name=name[..31]+"…";
            var open=Entry(depth==0?"\uE8BD":"\uE7EA",$"#{id}   {name}",()=>OpenChat(item.S("sid")));
            column.Children.Add(open);
            if(depth>0){
                var links=Row(Txt($"Step {item.N("step")}   ·   ",12,Dim));
                foreach(var ancestor in new[]{parent,root}.Distinct()){
                    var compare=Btn(Txt($"↔  #{ancestor}",12,ancestor==parent?Jade:Gold,false,Mono),()=>{
                        compareA=ancestor;compareB=id;OpenLab("Compare");CompareSelected();
                    },$"Compare #{id} with #{ancestor}",Rail);
                    compare.Padding=new(7,3,7,3);links.Children.Add(compare.Space(3));
                }
                column.Children.Add(links.Space(7,0,0,5));
            }
            var cell=Box(column,depth==0?Rail:Ground,7,4);
            if(depth>0){cell.BorderBrush=Paint(depth%2==1?Jade:Gold);cell.BorderThickness=new(2,0,0,0);}
            Add(cell.Space(12*Math.Min(6,depth),3));
            foreach(var child in children[id])Node(child,root,depth+1);
        }
        foreach(var entry in entries.Where(e=>e.N("parent")==0&&children.Contains((int)e.N("mid")))){
            int root=(int)entry.N("mid");Node(entry,root,0);
        }
    }
    void CompareSelected(){
        if(compareA==compareB||compareA==0||compareB==0){Flash("Choose two different replies.");return;}
        worker.Send(new{op="compare",a=compareA,b=compareB});
    }
    void CompareView(){
        var entries=labRows.Items("rows");
        Add(Label("COMPARE   /   RECENT REPLIES"));
        if(entries.Length<2){Add(Para("Complete two replies to compare timings, text and recorded scores.",14,Dim));return;}
        if(!entries.Any(e=>e.N("mid")==compareA))compareA=(int)entries[1].N("mid");
        if(!entries.Any(e=>e.N("mid")==compareB))compareB=(int)entries[0].N("mid");
        var selector=Col();var summary=Col();
        void Choose(){
            selector.Children.Clear();
            var options=Col();
            foreach(var item in entries){
                int id=(int)item.N("mid");
                var buttons=Row();
                foreach(string tag in new[]{"A","B"}){
                    bool on=id==(tag=="A"?compareA:compareB);
                    buttons.Children.Add(Btn(Txt(tag,13,on?Jade:Dim,on),()=>{
                        if(tag=="A")compareA=id;else compareB=id;summary.Children.Clear();Choose();
                    },$"{tag} reply {id}",on?"#20362F":Card));
                }
                buttons.Children.Add(Col(Txt(item.S("profile")+"   ·   #"+id,12,Gold),
                    Txt(item.S("preview"),12,Ink)).Space(10));
                options.Children.Add(buttons.Space(0,3));
            }
            var scroll=Scroll(options);scroll.MaxHeight=175;selector.Children.Add(scroll);
            var run=Primary($"Compare   #{compareA}   /   #{compareB}",CompareSelected);
            AutomationProperties.SetName(run,"Compare selected replies");
            selector.Children.Add(run);
        }
        Choose();Add(selector,summary);
        var c=comparison;var a=c.At("a");var b=c.At("b");
        if(a.N("mid")!=compareA||b.N("mid")!=compareB)return;
        var sa=a.At("stats");var sb=b.At("stats");
        void Pair(string label,string left,string right){
            var g=new UniformGrid{Rows=1,Columns=3};
            g.Children.Add(Txt(label,12,Dim));g.Children.Add(Txt(left,12,Jade,false,Mono));g.Children.Add(Txt(right,12,Gold,false,Mono));
            summary.Children.Add(g.Space(0,6));
        }
        summary.Children.Add(Label("OBSERVED   /   A  ×  B"));
        summary.Children.Add(Para(c.B("same_prompt")?"Matching request messages and tool schemas.":"Different or unverified prompt. Timings are descriptive only.",12,c.B("same_prompt")?Jade:Gold));
        Pair("Profile",sa.S("profile","—"),sb.S("profile","—"));
        foreach(var (label,key,format) in new[]{("Decode tok/s","tokens_per_second","0.00"),("First token s","first_token_seconds","0.000"),("Request s","seconds","0.000"),("Generated","completion_tokens","N0"),("Reused","prompt_tokens_cached","N0"),("Draft hits","draft_n_accepted","N0"),("Draft tries","draft_n","N0")})
            Pair(label,Figure(sa,key,format),Figure(sb,key,format));
        Pair("Reason chars",a.S("reasoning_chars"),b.S("reasoning_chars"));
        summary.Children.Add(Para($"Answer {(c.B("same_answer")?"identical":"differs")}    ·    Reasoning {(c.B("same_reasoning")?"identical":"differs")}",13,Ink).Space(0,12));
        if(c.At("shared").ValueKind==JsonValueKind.Number){
            string diff(string k)=>c.At(k).ValueKind==JsonValueKind.Number?"#"+(1+c.N(k)):"none seen";
            summary.Children.Add(Para($"Recorded prefix   {c.N("shared")} tokens\nFirst token difference   {diff("first_token")}\nFirst score difference   {diff("first_score")}\nMaximum |Δ log p|   {Figure(c,"maximum","G4","")}\nExpert rows paired   {c.N("route_pairs")}    ·    First difference   {(c.N("route_pairs")>0?diff("first_route"):"—")}",13,Dim).Space(0,9));
            foreach(var d in c.Items("differences")){
                var x=d.At("a");var y=d.At("b");
                int pos=(int)d.N("index");
                string tags=string.Join(" + ",new[]{"token","score","route"}.Where(k=>c.N("first_"+k,-1)==pos));
                summary.Children.Add(Label($"#{pos+1:N0}    /    {tags.ToUpperInvariant()}"));
                Pair("Token",Piece(x),Piece(y));
                Pair("ID",x.S("id","—"),y.S("id","—"));
                Pair("Probability",Percent(Prob(x)),Percent(Prob(y)));
                Pair("Channel",x.S("channel","—"),y.S("channel","—"));
            }
        }else summary.Children.Add(Para("Score comparison requires two recordings with matching model identity.",12,Dim));
        foreach(var entry in new[]{a,b}){
            summary.Children.Add(Entry("\uE8BD","Open reply #"+entry.N("mid"),()=>OpenChat(entry.S("sid"))));
            summary.Children.Add(Para(entry.S("answer")+(entry.B("truncated")?"…":""),13,Ink));
        }
        summary.Children.Add(Entry("\uE896","Export local comparison",()=>SaveText(c.GetRawText(),"Aperture comparison.json")));
    }
}