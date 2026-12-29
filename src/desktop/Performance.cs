
using System.Windows.Controls.Primitives;
namespace Aperture;

partial class Shell {
    JsonElement instanceInfo, expertStats;
    JsonElement enabled;
    string customName="";
    JsonElement[] customOptions=[];
    int schemaChars;
    readonly List<JsonElement> measurements=[];
    readonly List<(string name,double ms)> toolTimes=[];
    string inspectorMode="Speed";
    void InspectTab(string name){
        if(forking)return;
        if(name=="Lab"){OpenLab(labPage);return;}
        inspectorMode=name;
        if(name=="Lens")viewMid=-1;
        Inspector();
    }
    void Tabs(){
        var row=new UniformGrid{Rows=1,Columns=6};
        foreach(string name in new[]{"Speed","Lens","Tokens","Field","Tune","Lab"}){
            var current=name==inspectorMode;
            var b=Btn(Txt(name,13,current?Ink:Dim,current),()=>InspectTab(name),name+" view",current?"#3A393C":Rail);
            b.Padding=new(2,6,2,6);
            AutomationProperties.SetAutomationId(b,"Tab_"+name);
            row.Children.Add(b);
        }
        Add(row.Space(0,0,0,14));
    }
    static string Figure(JsonElement e,string prop,string format,string unit="") =>
        e.At(prop).ValueKind==JsonValueKind.Number?e.N(prop).ToString(format)+unit:"—";
    FrameworkElement Meter(double share,string color){
        var filled=Math.Clamp(share,0,1);
        var g=new Grid{Height=5};
        g.ColumnDefinitions.Add(new(){Width=new(filled,GridUnitType.Star)});
        g.ColumnDefinitions.Add(new(){Width=new(1-filled,GridUnitType.Star)});
        g.Children.Add(Box(null,color,2));
        return Layer(Box(null,Line,2),g).Space(0,9,0,6);
    }
    // Absolute length shows the request size. Color shows which part the engine reused.
    void PromptHistory(){
        var points=measurements.TakeLast(6).Where(x=>
            x.At("prompt_tokens_cached").ValueKind==JsonValueKind.Number &&
            x.N("prompt_tokens_total")>0 && x.N("prompt_tokens_cached")>=0 &&
            x.N("prompt_tokens_cached")<=x.N("prompt_tokens_total")).ToArray();
        if(points.Length==0)return;
        double scale=points.Max(x=>x.N("prompt_tokens_total"));
        var chart=Col();
        foreach(var sample in points){
            double length=sample.N("prompt_tokens_total"),hit=sample.N("prompt_tokens_cached");
            var track=new Grid{Height=8};
            track.ColumnDefinitions.Add(new(){Width=new(hit,GridUnitType.Star)});
            track.ColumnDefinitions.Add(new(){Width=new(length-hit,GridUnitType.Star)});
            track.ColumnDefinitions.Add(new(){Width=new(scale-length,GridUnitType.Star)});
            var reused=Box(null,Jade,2);
            var fresh=Box(null,Gold,2);
            Grid.SetColumn(fresh,1);
            track.Children.Add(reused);
            track.Children.Add(fresh);
            string info=$"{sample.S("profile",selected)}   /   {length:N0} tokens\n{hit:N0} reused   ·   {length-hit:N0} new\nPrefill   {Figure(sample,"prompt_ms","N0"," ms")}";
            var strip=Layer(Box(null,Line,2),track);
            strip.ToolTip=info;
            AutomationProperties.SetName(strip,info);
            chart.Children.Add(strip.Space(0,3,0,3));
        }
        Add(chart.Space(0,7,0,4),
            Row(Txt("Reused",11,Jade,true),Txt("New",11,Gold,true).Space(12),Txt($"Max {scale:N0}",11,Sub,false,Mono).Space(12)),
            Txt(points.Length==1?"One measured prompt":"Measured prompts   /   latest at bottom",11,Sub).Space(0,4,0,6));
    }
    void Performance(){
        FlowPanel();
        if(latest.ValueKind==JsonValueKind.Object){
            var st=latest;
            var rate=Figure(st,"tokens_per_second","0.0");
            var top=Row(Txt(rate,32,Accent,true,Mono),Txt("tok/s",14,Dim).Space(8,9));
            Add(Col(Txt("LAST DECODE",11,Sub,false,Mono),top,Para(st.S("model",modelName.Text).Split('/').Last()+"   ·   "+st.S("profile",selected),12,Dim)).Space(0,3));
            var bar=new UniformGrid{Columns=16,Rows=1,Height=48};
            var last=measurements.TakeLast(16).ToArray();
            var max=last.Select(e=>e.N("tokens_per_second")).DefaultIfEmpty().Max();
            for(int i=0;i<16;i++){
                var value=i<last.Length?last[i].N("tokens_per_second"):0;
                var b=Box(null,i==last.Length-1?Accent:value>0?"#925544":Line,2).Place(Wide,Bottom).Space(1,0,2);
                b.Height=value<=0?2:Math.Clamp(48*value/Math.Max(max,0.001),3,48);
                if(i<last.Length)b.ToolTip=Figure(last[i],"tokens_per_second","0.00"," tok/s");
                bar.Children.Add(b);
            }
            Add(bar.Space(0,9,0,6),Txt("Recent rounds   /   oldest first",11,Sub),
                Label("RESPONSE"),Metric("First delta",Figure(st,"first_token_seconds","0.00"," s")),
                Metric("First content",Figure(st,"first_content_seconds","0.00"," s")),
                Metric("Generation",Figure(st,"predicted_ms","N0"," ms")),
                Metric("Output tokens",Figure(st,"completion_tokens","N0")));
            double cached=st.N("prompt_tokens_cached"),total=st.N("prompt_tokens_total");
            Add(Label("PROMPT REUSE"));
            if(st.S("profile",selected)=="Qwen3.8 Focus")
                Add(Para("Adaptive checkpoints active. Reuse includes the entire cached prefix.",12,Gold).Space(0,0,0,6));
            else if(st.S("profile",selected)=="Qwen3.8 Edit")
                Add(Para("Edit checkpoints enabled. Reuse below includes all cached prompt tokens.",12,Gold).Space(0,0,0,6));
            if(total>0&&st.At("prompt_tokens_cached").ValueKind==JsonValueKind.Number)
                {
                    Add(Metric($"{cached:N0} of {total:N0} tokens",$"{cached/total:P1}"));
                    PromptHistory();
                }
            else Add(Para("No prefix count returned.",13,Sub));
            if(st.S("prefix_change")!="")Add(Para("Request  ·  "+st.S("prefix_change"),12,Sub).Space(0,1,0,4));
            Add(Metric("New input",Figure(st,"prompt_tokens_new","N0")),
                Metric("Prefill",Figure(st,"prompt_ms","N0"," ms")),
                Metric("Prefill speed",Figure(st,"prompt_per_second","N0"," tok/s")));
            if(st.N("dedup_saved")>0)Add(Metric("Reuse savings",Figure(st,"dedup_saved","N0"," est.")));
            var drafts=st.N("draft_n");var hits=st.N("draft_n_accepted");
            double hitsNow=expertStats.N("small_hits");
            double all=hitsNow+expertStats.N("small_misses");
            if((selected=="Expert"||selected=="Custom Stream"||selected=="Qwen4 Stream"||selected=="Qwen4 Stream+"||selected.EndsWith("Forecast"))&&all>0){
                Add(Label("EXPERT CACHE"),Metric("Small-batch hits",$"{hitsNow/all:P1}"),Meter(hitsNow/all,Jade),
                    Metric("Uploaded",$"{expertStats.N("uploaded")/1073741824:0.00} GiB"),
                    Metric("CPU fallback",Figure(expertStats,"cpu","N0")),
                    Para("Sampled totals since load. The engine reports every 128 lookups.",12,Sub));
            }
            if(sendToDone>=0){
                Add(Label("DESKTOP   /   LAST TURN"));
                if(sendToContent>=0)Add(Metric("Send to first content",$"{sendToContent:0.00} s"));
                Add(Metric("Send to completion event",$"{sendToDone:0.00} s"));
            }
            Add(Label("CONTEXT ESTIMATE"),
                Metric("Instructions + tools",Figure(st,"fixed_estimate","N0")),
                Metric("History",Figure(st,"history_estimate","N0")),
                Metric("Reserved for reply",Figure(st,"reserve_estimate","N0")));
            if(st.N("window_groups")>0){
                var before=st.N("history_estimate")+st.N("window_saved");
                Add(Label("ACTIVE TOOL HISTORY"),
                    Metric("Exchanges condensed",Figure(st,"window_groups","N0")),
                    Metric("Context freed",Figure(st,"window_saved","N0"," est. tokens")),
                    Meter(st.N("window_saved")/Math.Max(1,before),Gold),
                    Para("The full transcript stays in this chat. The model sees a shorter history.",12,Sub));
            }
            if(st.N("repeat_warnings")>0)
                Add(Metric("Repeat notices this turn",Figure(st,"repeat_warnings","N0")));
            if(st.N("repeated_pairs")>0)
                Add(Metric("Repeat copies folded",Figure(st,"repeated_pairs","N0")));
            Add(Label("DRAFT ACCEPTANCE"));
            if(drafts>0&&st.At("draft_n_accepted").ValueKind==JsonValueKind.Number)
                Add(Metric($"{hits:N0} of {drafts:N0} proposals",$"{hits/drafts:P1}"),Meter(hits/drafts,Gold));
            else Add(Para("No draft counts reported for this round.",12,Dim));
            if(!string.IsNullOrEmpty(st.S("turn_id"))){
                var rounds=measurements.Where(x=>x.S("turn_id")==st.S("turn_id")).ToList();
                Add(Label("THIS TURN"),Metric("Model rounds",rounds.Count.ToString()),
                    Metric("Model requests",$"{rounds.Sum(x=>x.N("seconds")):0.00} s"),
                    Metric("To end of last stream",$"{st.N("round_start_ms")/1000+st.N("seconds"):0.00} s"));
                foreach(var t in toolTimes.TakeLast(8))
                    Add(Metric(t.name,t.ms.ToString("N0")+" ms"));
                if(toolTimes.Count>0) Add(Para("Tool times include approval waits. Concurrent reads may overlap.",12,Sub));
            }
            string[] keys=["profile","model","context","tokenizer","turn_id","round","temperature","prompt_ms","predicted_ms",
                "completion_tokens","prompt_tokens_cached","prompt_tokens_new","tokens_per_second","draft_n","draft_n_accepted",
                "first_token_seconds","first_content_seconds","round_start_ms","seconds","prefix_change","dedup_saved",
                "history_estimate","fixed_estimate","reserve_estimate","window_groups","window_saved","repeat_warnings","repeated_pairs"];
            var download=measurements.Select(e=>keys.Where(k=>e.At(k).ValueKind!=JsonValueKind.Undefined)
                .ToDictionary(k=>k,k=>e.At(k))).ToArray();
            Add(Entry("\uE896","Save timings as JSON",()=>SaveText(JsonSerializer.Serialize(new{rounds=download,streamEvents=new{interval_ms=delivery.Millis,reasoning=delivery.Reason.Take(delivery.Used),reply=delivery.Text.Take(delivery.Used)},lastTurn=new{sendToContent=sendToContent<0?(double?)null:sendToContent,sendToDone=sendToDone<0?(double?)null:sendToDone},expertTotals=expertStats.ValueKind==JsonValueKind.Object?(JsonElement?)expertStats:null},new JsonSerializerOptions{WriteIndented=true}),"Aperture timings.json")).Space(0,10));
        }else{
            Add(Para("Send a message to measure generation, prompt reuse and draft acceptance. Token recording can stay off.",14));
        }
        Add(Label("LOADED ENGINE"),Para(instanceInfo.S("file",ready?modelName.Text:"Waiting for model…"),13,Ink));
        if(instanceInfo.ValueKind==JsonValueKind.Object){
            Add(Metric("File size",Figure(instanceInfo,"size_gib","0.00"," GiB")),
                Metric("Load time",Figure(instanceInfo,"load_s","0.0"," s")),
                Metric("Context",Figure(instanceInfo,"context","N0")),
                Metric("Draft",instanceInfo.S("draft","—")),Para(instanceInfo.S("engine"),11,Sub));
        }
        Add(Label("WORKSPACE"),Metric("Tool policy",cfg.S("tools_mode","off")),
            Metric("Schema size",$"{schemaChars:N0} chars"));
        if(enabled.ValueKind==JsonValueKind.Array)
            Add(Para(string.Join("   ·   ",enabled.EnumerateArray().Select(x=>x.GetString())),12,Dim));
    }
    void OpenGguf(){
        if(!Safe()||loading||transfer!=null)return;
        var pick=new OpenFileDialog{Title="Open a local text model",Filter="GGUF checkpoints|*.gguf"};
        if(pick.ShowDialog(this)!=true)return;
        worker.Send(new{op="custom",path=pick.FileName});ClosePanel();
    }
}
