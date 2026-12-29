using System.Windows.Controls.Primitives;
namespace Aperture;

partial class Shell {
    bool benchBusy,benchCancel,benchScores=true;
    string benchSuite="code";
    JsonElement benchResult,benchPrior;
    readonly Dictionary<string,JsonElement> benchRuns=new();

    static string Policy(JsonElement r)=>r.S("flow","off")=="off"?"Stock":r.S("flow");
    static string BenchName(string suite)=>suite switch{
        "arc"=>"ARC-Challenge · 1,172", "recall"=>"Context recall · 9 checks",
        "edits"=>"Edits · 3 checks", "gsm10"=>"GSM8K · 10 sample", "gsmfull"=>"GSM8K · full test", _=>"Code · 4 checks"};
    static string EngineKey(JsonElement r){
        var pair=(r.S("engine"),r.S("scorer"));
        if((r.S("version") is "1.4.0" or "1.4.1" or "1.4.2")&&r.S("capture")=="Ambient"&&
            (pair==("b13145-efa8709c5","reference")||pair==("b13145-efa8709c","relay")))
            return "flow-ambient";
        return "literal-"+r.S("engine");
    }
    static string RunKey(JsonElement receipt)=>string.Join("|",new[]{"protocol","dataset","suite","model_sample","model_bytes","recorded","limit","seed","temperature","profile","context","capture","routes","tune","driver","gpu","engine","draft","version"}.Select(k=>k=="engine"?EngineKey(receipt):receipt.S(k)));
    void StopBenchmark(){
        if(!benchBusy||benchCancel)return;
        benchCancel=true;
        worker.Send(new{op="cancel_benchmark"});
        if(panelType=="Inspector"&&inspectorMode=="Lab"&&labPage=="Bench")Inspector();
    }
    void StartBenchmark(){
        if(benchBusy||!ready||!Safe()||loading)return;
        string file=null;
        if(benchSuite=="arc"){
            var dialog=new Microsoft.Win32.OpenFileDialog{Title="Choose verified ARC-Challenge JSON",Filter="Prepared ARC-Challenge|*.json"};
            if(dialog.ShowDialog(this)!=true)return;
            if(!Confirm("Run all 1,172 science questions? You can cancel the benchmark at any time."))return;
            file=dialog.FileName;
        }
        if(benchSuite=="gsmfull"){
            var dialog=new Microsoft.Win32.OpenFileDialog{Title="Select the original GSM8K test.jsonl",Filter="GSM8K test file|*.jsonl"};
            if(dialog.ShowDialog(this)!=true)return;
            if(!Confirm("Run all 1,319 questions? This can take hours. The model will be busy until the test finishes or you cancel it."))return;
            file=dialog.FileName;
        }
        if(HasSnapshot()&&!Confirm("Running a benchmark clears the current replay window. Continue?"))return;
        ExpireSnapshot();
        benchResult=benchPrior=default;benchBusy=true;benchCancel=false;
        worker.Send(new{op="benchmark",suite=benchSuite,scores=benchScores,file});
        UpdateStatus();Inspector();
    }
    void OnBenchmark(JsonElement ev){
        benchResult=ev.At("receipt");
        benchBusy=ev.S("type")=="bench_progress";
        if(!benchBusy&&benchResult.B("complete")){
            string key=RunKey(benchResult);
            benchRuns.TryGetValue(key,out benchPrior);
            benchRuns[key]=benchResult;
        }
        UpdateStatus();
        if(panelType=="Inspector"&&inspectorMode=="Lab"&&labPage=="Bench")Inspector();
        else if(!benchBusy)Flash("Benchmark "+benchResult.S("state")+". See Lab → Bench.");
    }
    static void ExportBench(JsonElement receipt,Shell owner){
        owner.SaveText(JsonSerializer.Serialize(receipt,new JsonSerializerOptions{WriteIndented=true}),
            "Aperture "+receipt.S("suite")+" "+receipt.S("scorer")+".json");
    }
    void BenchView(){
        bool ok=ready&&!busy&&!rebuilding&&!loading&&(supportsAfter||(selected.StartsWith("Custom")&&capture=="Ambient"))&&(capture is "Ambient" or "Replay")&&!instanceInfo.B("fence");
        var tabs=new UniformGrid{Rows=2,Columns=3};
        foreach(string id in new[]{"code","edits","recall","gsm10","gsmfull","arc"}){
            var name=id=="arc"?"ARC · 1,172":id=="recall"?"Recall · 9":id=="code"?"Code · 4":id=="edits"?"Edits · 3":id=="gsm10"?"Math · 10":"Full · 1,319";
            bool on=benchSuite==id;
            var b=Btn(Txt(name,12,on?Ink:Dim,on),()=>{benchSuite=id;Inspector();},BenchName(id),on?Card:Ground);
            b.Padding=new(1,7,1,7);b.IsEnabled=!benchBusy;tabs.Children.Add(b);
        }
        Add(tabs.Space(0,3,0,9));
        if(benchBusy){
            var summary=benchResult.At("summary");
            var n=summary.N("graded");var total=benchResult.N("requested");
            var title=benchCancel?"Stopping…":total==0||benchResult.S("state")=="warming"?"Warming up…":$"Question {Math.Min(n+1,total):N0} of {total:N0}";
            Add(Label("LOCAL BENCHMARK    /    "+selected.ToUpperInvariant()),
                Txt(title,22,Ink,true).Space(0,8),Meter(n/Math.Max(1,total),Jade));
            if(n>0)Add(Metric("Correct so far",$"{summary.N("correct")} / {n}"),benchSuite=="arc"?Metric("Throughput",$"{n/Math.Max(.001,summary.N("wall")):N1} questions/s"):Metric("Generation",$"{summary.N("tps"):N2} tok/s"),Metric("Elapsed requests",$"{summary.N("wall"):N1} s"));
            if(total>20&&n>=5)Add(Metric("Estimated remaining",$"~{Math.Ceiling(summary.N("wall")*(total-n)/n/60):N0} min"));
            var stop=Entry("\uE71A","Cancel benchmark",StopBenchmark,"Esc",Accent);stop.IsEnabled=!benchCancel;
            Add(stop.Space(0,12),Para("Keep using the Inspector while this runs. Prompts and replies stay out of chat history.",12,Dim));
            return;
        }
        if(benchResult.ValueKind==JsonValueKind.Object){
            if(benchResult.B("complete"))BenchCard(benchResult);
            else Add(Para(benchResult.S("state")=="cancelled"?"Cancelled. Partial results excluded.":benchResult.S("problem","Run failed."),13,Gold).Space(0,4,0,9));
        }
        Add(Label("NEXT RUN    /    "+selected.ToUpperInvariant()),
            Para(benchSuite switch{
                "arc"=>"Choose the original ARC-Challenge test set converted with tools/Prepare-ARC.py. The file is checked before use. One constrained letter per question, no examples.",
                "recall"=>"Find a value at 10%, 50% and 90% depth in ledgers of 32, 128 and 384 rows. The model must return the exact JSON array. This local diagnostic requests thinking off.",
                "edits"=>"Copy an array, change one entry, then change three. Every value must match. Try Echo in Replay to measure draft acceptance.",
                "gsm10"=>"Ten fixed questions from the public GSM8K test set. This sample is for quick comparisons.",
                "gsmfull"=>"Choose the official test.jsonl from openai/grade-school-math. The file is verified locally. Allow several hours.",
                _=>"Four local Python and JSON questions. Exact answers are checked without running generated code."},13,Dim).Space(0,8));
        if(benchSuite is "gsm10" or "gsmfull")Add(Para("Zero-shot. The final line must begin with #### followed by the number. Truncated answers count as misses.",12,Sub).Space(0,5));
        var scores=Toggle("Compare token probabilities",benchScores,b=>benchScores=b);
        Add(scores.Space(0,9),Para("One warm-up, then fresh prompts. No tools, saved memories or chat history. Results stay in this window until exported.",12,Dim).Space(0,6));
        if(!ok){
            Add(Para("Use a local GGUF in Ambient, or an idle Replay-compatible Inkling or Qwen3.8 profile. Disable upload waits.",12,Gold).Space(0,8));
            return;
        }
        var run=Primary("Run benchmark",StartBenchmark);
        AutomationProperties.SetName(run,"Run benchmark");
        if(selected=="Echo"&&capture=="Replay")Add(Para(instanceInfo.B("stride")?"Stride   ·   8–16 tokens   ·   Bench only":"Echo   ·   Fixed limit, 16 tokens",12,Jade).Space(0,6));
        if((selected is "Sprint" or "Echo") && capture=="Replay")Add(Metric("Expert cache",Policy(instanceInfo)));
        Add(run,Para($"Current decoder   ·   {capture}   /   {instanceInfo.S("scores","reference")}",12,Jade).Space(0,7),
            Para("Repeat this suite with the same profile and score option to compare runs. For scored runs, select Use Relay in Lens or enable overlap in Replay.",12,Dim).Space(0,5));
    }
    void BenchCard(JsonElement receipt){
        var rows=receipt.Items("rows");var sum=receipt.At("summary");
        var count=rows.Length;
        var rate=sum.N("tps");
        var score=sum.N("correct");
        var bars=new UniformGrid{Rows=1,Columns=Math.Min(count,48),Height=37};
        int columns=bars.Columns;
        for(int i=0;i<columns;i++){
            var part=rows[(count*i/columns)..(count*(i+1)/columns)];
            double percent=part.Count(r=>r.B("correct"))/(double)part.Length;
            var mark=Box(null,percent==1?Jade:percent==0?Accent:Gold,2).Space(1,1,1,1);
            mark.ToolTip=part.Length==1?$"Case {part[0].S("task")}   /   {(percent==1?"correct":"miss")}   /   {part[0].N("wall"):N2} s":$"{part.Length} questions    {percent:P1} correct";
            bars.Children.Add(mark);
        }
        var header=Layer(Txt($"{score:N0} / {count:N0}",26,Ink,true).Place(UI.Left),
            Txt(receipt.S("suite")=="arc"?$"{score*100.0/count:0.0}%":$"{rate:0.00} tok/s",16,Jade,true,Mono).Place(Right));
        var flag=rows.Any(r=>r.Items("lanes").Any(l=>l.GetInt32()==4))?"Relay active":receipt.B("recorded")&&receipt.S("scorer")=="relay"?"Relay requested":receipt.B("recorded")?"Scores on":"Scores off";
        Add(Box(Col(Txt(BenchName(receipt.S("suite")).ToUpperInvariant()+"    /    "+receipt.S("profile"),12,Dim,true,Mono),
            header.Space(0,8),bars.Space(0,9),
            Txt(count>48?"Mint   all correct    ·    Gold   mixed    ·    Copper   missed":"Mint   correct    ·    Copper   missed",11,Dim).Space(0,3),
            Metric("Wall time",$"{sum.N("wall"):N2} s"),Metric("Output",$"{sum.N("tokens"):N0} tokens"),
            Metric("First text · median",$"{sum.N("first_ms"):N0} ms"),
            Metric("First text · p95",$"{sum.N("p95_ms"):N0} ms"),
            Metric("Truncated",$"{sum.N("limited"):N0}"),Metric(receipt.S("capture"),flag)),Rail,12,14,Line).Space(0,4));
        if(receipt.S("suite")=="recall"&&rows.Length==9){
            var cells=new UniformGrid{Columns=4,Rows=4};
            foreach(string label in new[]{"TOKENS","10%","50%","90%"})cells.Children.Add(Txt(label,11,Dim,true,Mono).Place(UI.Mid).Space(0,6));
            for(int i=0;i<9;i+=3){
                var group=rows[i..(i+3)];
                cells.Children.Add(Txt($"{group.Max(r=>r.N("prompt_tokens")):N0}",13,Ink,true,Mono).Place(UI.Mid).Space(0,7));
                foreach(var r in group){
                    var mark=Box(Txt(r.B("correct")?"Pass":r.S("finish")=="length"?"Limit":"Miss",12,Ground,true).Place(UI.Mid),r.B("correct")?Jade:Gold,5,5);
                    mark.ToolTip=$"{r.N("prompt_tokens"):N0} input tokens · {r.N("first_ms"):N0} ms to first text";
                    cells.Children.Add(mark.Space(2,2,2,2));
                }
            }
            Add(Label("RECALL    /    TARGET DEPTH"),cells,Para("Maximum input tokens per row. Hover for exact prompt size and first text latency.",12,Dim).Space(0,6));
        }
        var traffic=rows.Select(r=>r.At("traffic")).Where(t=>t.N("calls")>0).ToArray();
        if(traffic.Length>0){
            double hits=traffic.Sum(t=>t.N("hits")), fills=traffic.Sum(t=>t.N("fills")), cpu=traffic.Sum(t=>t.N("cpu"));
            double kept=traffic.Sum(t=>t.N("calls")), total=traffic.Sum(t=>t.N("total"));
            var split=new Grid{Height=12};
            double all=Math.Max(1,hits+fills+cpu);
            var legend=new UniformGrid{Rows=1,Columns=3};
            foreach(var (name,amount,color) in new[]{("GPU hits",hits,Jade),("Uploads",fills,Gold),("CPU",cpu,"#96BDEE")}){
                var part=Box(null,color,2);
                part.ToolTip=$"{name}    ·    {amount:N0} of {all:N0}";
                split.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(amount,GridUnitType.Star)});
                Grid.SetColumn(part,split.Children.Count);
                split.Children.Add(part);
                legend.Children.Add(Col(Txt($"{amount/all:P1}",14,color,true,Mono),Txt(name,11,Dim)));
            }
            AutomationProperties.SetName(split,$"GPU hits {hits:N0}, expert uploads {fills:N0}, CPU misses {cpu:N0}");
            Add(Label("EXPERT CACHE    /    "+Policy(receipt).ToUpperInvariant()),split.Space(0,6),legend.Space(0,6),
                Metric("Expert uploads",$"{traffic.Sum(t=>t.N("bytes"))/1048576:N1} MiB"),
                Para($"{kept:N0} single-token calls retained from {total:N0} total calls across all batch sizes. Up to 1,024 calls per answer.",12,Dim));
        }
        var proposed=rows.Sum(r=>r.N("proposed"));
        var accepted=rows.Sum(r=>r.N("accepted"));
        if(receipt.S("profile")=="Echo"){
            bool adaptive=receipt.B("stride");
            Add(Label(adaptive?"STRIDE    /    ADAPTIVE":"ECHO    /    FIXED LIMIT"));
            if(proposed>0){
                Add(Metric("Drafts accepted",$"{accepted:N0} / {proposed:N0}    {accepted/proposed:P1}"),
                    Meter(accepted/proposed,Jade),Metric("Accepted per output token",$"{accepted/Math.Max(1,sum.N("tokens")):P1}"));
            }else Add(Para("No draft tokens proposed in this run.",12,Dim));
        }
        if(benchPrior.ValueKind==JsonValueKind.Object){
            var prior=benchPrior.Items("rows");
            if(prior.Length==count && prior.Zip(rows).All(p=>p.First.S("input_hash")==p.Second.S("input_hash"))){
                int matches=prior.Zip(rows).Count(p=>p.First.S("output_hash")==p.Second.S("output_hash")&&p.First.S("finish")==p.Second.S("finish")&&p.First.N("tokens")==p.Second.N("tokens"));
                var old=benchPrior.At("summary");
                Add(Label("PREVIOUS    /    "+benchPrior.S("scorer").ToUpperInvariant()+(benchPrior.B("stride")?"   ·   STRIDE":"")),
                    Metric("Scoring",benchPrior.S("scorer")+" → "+receipt.S("scorer")),
                    Metric("Correct",$"{old.N("correct"):N0} → {sum.N("correct"):N0}   /   {count}"),
                    Metric("Time",$"{old.N("wall"):N2} → {sum.N("wall"):N2} s"),
                    receipt.S("suite")=="arc"?Metric("Accuracy",$"{100*old.N("correct")/count:N1} → {100*score/count:N1}%"):Metric("Generation",$"{old.N("tps"):N2} → {rate:N2} tok/s"),
                    Metric("Identical replies",$"{matches} / {count}"));
                if((receipt.S("profile") is "Echo" or "Sprint") && receipt.S("capture")=="Replay")
                    Add(Metric("Cache",Policy(benchPrior)+" → "+Policy(receipt)));
                if(receipt.S("engine")!=benchPrior.S("engine"))
                    Add(Para("Stock and Relay use separate builds of the same decoder revision. Both tags are kept in the exports.",12,Dim));
                if(receipt.B("recorded")){
                    int same=prior.Zip(rows).Count(p=>p.First.S("score_hash")==p.Second.S("score_hash"));
                    Add(Metric("Identical score traces",$"{same} / {count}"));
                }
            }
        }
        Add(Entry("\uE896","Export benchmark JSON",()=>ExportBench(receipt,this)),Rule().Space(0,6,0,10));
    }
}
