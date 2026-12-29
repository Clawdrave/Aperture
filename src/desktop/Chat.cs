using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Documents;
using System.Windows.Media.Animation;
namespace Aperture;
partial class Shell {
    
    dynamic voice;
    string pendingDraft;
    object[] pendingFiles=[];
    string[] pendingNames=[];
    bool Safe(){
        if(benchBusy){Flash("Finish the benchmark first.");return false;}
        if(rebuilding){Flash("Wait for the replay to finish.");return false;}
        if(tuning){Flash("Finish calibration first.");return false;}
        if(!busy)return true;
        Flash("Stop the current reply first.");return false;
    }
    void ClearConversation(){
        viewMid=-1;liveSamples.Clear();livePaint=null;EndDictation();timeline.Children.Clear();traces.Clear();stream=null;streamDirty=false;latest=default;sendToContent=sendToDone=-1;measurements.Clear();toolTimes.Clear();ResetFlow();
        files.Clear();filenames.Clear();chips.Children.Clear();used=0;
        prompt.Clear();remember=false;RefreshControls();ClosePanel();StopVoice();
        notice.Visibility=Gone;
    }
    void NewChat(){
        if(!Safe())return;
        ClearConversation();sid=null;title.Text="";search.Clear();SetEmpty(true);UpdateStatus();
        worker.Send(new{op="history"});prompt.Focus();
    }
    void OpenChat(string id){
        if(!Safe())return;
        worker.Send(new{op="open",sid=id});
    }
    void PickFiles(){
        if(forking)return;
        var dialog=new OpenFileDialog{Multiselect=true,Title="Attach documents or text"};
        if(dialog.ShowDialog(this)==true)Attach(dialog.FileNames);
    }
    void Attach(string[] paths){
        if(forking)return;
        foreach(var path in paths){
            try{
                if(files.Count>=10)throw new IOException("You can attach up to ten files.");
                var info=new FileInfo(path);
                if(info.Length>20*1024*1024)throw new IOException("Maximum attachment size is 20 MB.");
                string name=info.Name, ext=info.Extension.ToLowerInvariant();
                if(new[]{".docx",".pptx",".xlsx",".pdf",".odt",".ods",".odp"}.Contains(ext))
                    files.Add(new{name,data=Convert.ToBase64String(File.ReadAllBytes(path))});
                else{
                    var text=File.ReadAllText(path);
                    if(text.Length>2000000)throw new IOException("Attach a text file under 2 million characters.");
                    if(text.Contains('\0'))throw new IOException("Only documents and text files are supported.");
                    files.Add(new{name,text});
                }
                filenames.Add(name);
            } catch(Exception ex){Flash(ex.Message);}
        }
        FileChips();prompt.Focus();
    }
    void FileChips(){
        chips.Children.Clear();var wrap=new WrapPanel();
        for(int i=0;i<files.Count;i++){
            int index=i;
            var b=Btn(Row(Icon("\uE8A5",13,Accent),Txt(filenames[i],12).Space(6),Icon("\uE711",10).Space(7)),()=>{
                 files.RemoveAt(index);filenames.RemoveAt(index);FileChips();},"Remove attachment",Card);
            b.MaxWidth=220;wrap.Children.Add(b.Space(3,2,4,7));
        }
        chips.Children.Add(wrap);
    }
    void SaveLibrary(){
        if(!Safe()||benchBusy)return;
        var f=new SaveFileDialog{FileName=$"Aperture chats {DateTime.Now:yyyy-MM-dd HHmmss}.zip",Filter="Private chat archive|*.zip",Title="Choose a new ZIP file",AddExtension=true};
        if(f.ShowDialog(this)!=true)return;
        if(File.Exists(f.FileName)){Flash("Choose a new filename. Your old backup is unchanged.");return;}
        Flash("Writing and verifying private backup…");
        worker.Send(new{op="library_backup",file=f.FileName});
    }
    void Import(){
        if(!Safe())return;
        var f=new OpenFileDialog{Filter="Aperture chat|*.json",Title="Import an Aperture conversation"};
        if(f.ShowDialog(this)==true)Try(()=>worker.Send(new{op="import",data=JsonSerializer.Deserialize<JsonElement>(File.ReadAllText(f.FileName))}));
    }
    void Try(Action action){try{action();}catch(Exception ex){Flash(ex.Message);}}
    void SaveText(string value,string name){
        var f=new SaveFileDialog{FileName=name,Filter="File|*.*"};
        if(f.ShowDialog(this)==true)Try(()=>{File.WriteAllText(f.FileName,value);Flash("Saved "+Path.GetFileName(f.FileName));});
    }
    bool completedTurn;
    readonly Queue<string> pendingTurns=new();
    double sendToContent=-1,sendToDone=-1;
    Button queueBtn;
    void Steer(){
        if(forking||files.Count!=0||microphone!=null||prompt.Text.Trim()==""||prompt.Text.Length>8192){
            Flash("Use a text instruction up to 8,192 characters.");return;
        }
        worker.Send(new{op="steer",text=prompt.Text});prompt.Clear();
    }
    void QueueText(){
        if(forking||pendingTurns.Count>=12||files.Count>0||string.IsNullOrWhiteSpace(prompt.Text)||microphone!=null){
            Flash("Queue up to 12 text messages. Attachments and voice stay in the composer.");return;
        }
        pendingTurns.Enqueue(prompt.Text);
        prompt.Clear();queueBtn.Content=$"{pendingTurns.Count} queued   ·   Review";queueBtn.Visibility=On;
    }
    void RestoreQueue(bool send=false){
        if(pendingTurns.Count==0)return;
        var canSend=send&&prompt.Text==""&&files.Count==0&&microphone==null&&ready&&sid!=null;
        if(canSend){
            prompt.Text=pendingTurns.Dequeue();
            queueBtn.Content=$"{pendingTurns.Count} queued   ·   Review";
            if(pendingTurns.Count==0)queueBtn.Visibility=Gone;
            Send();
        }else{
            prompt.Text=string.Join("\n\n",pendingTurns)+(prompt.Text==""?"":"\n\n"+prompt.Text);
            pendingTurns.Clear();queueBtn.Visibility=Gone;prompt.Focus();
        }
    }
    void Send(){
        if(benchBusy){Flash("Finish the benchmark first.");return;}
        if(instanceInfo.B("stride")||instanceInfo.S("flow") is "window" or "decay" or "hybrid"){
            Flash("Benchmark only. Restore the standard policy in Lens or select Ambient to chat.");
            return;
        }
        if(rebuilding){Flash("Wait for the replay to finish.");return;}
        if(busy){RestoreQueue();worker.Send(new{op="stop"});return;}
        if(tuning){Flash("Finish calibration first.");return;}
        if(!ready){Flash(loading?"The model is loading. Your draft will be here when it’s ready.":lastError);return;}
        if(string.IsNullOrWhiteSpace(prompt.Text)&&files.Count==0)return;
        EndDictation();var text=prompt.Text;
        completedTurn=false;busy=true;sendToContent=sendToDone=-1;watch.Restart();ResetFlow();stuckBottom=true;
        if(sid==null)title.Text=string.IsNullOrWhiteSpace(text)?filenames[0]:text.Split('\n')[0];
        StopVoice();
        if(panelType!="Inspector")ClosePanel();
        notice.Visibility=Gone;SetEmpty(false);runningText.Visibility=On;runningText.Text="Preparing context…";
        pendingDraft=text;pendingFiles=files.ToArray();pendingNames=filenames.ToArray();
        worker.Send(new{op="turn",sid,text,attachments=pendingFiles,remember});
        files.Clear();filenames.Clear();FileChips();remember=false;prompt.Clear();RefreshControls();UpdateStatus();prompt.Focus();
    }
    void Event(JsonElement ev){
        var type=ev.S("type");
        switch(type){
            case "interrupted":
                if(!busy&&Confirm("Aperture closed during a reply. Reopen the saved chat? No commands will be repeated.\n\n"+ev.S("title")))OpenChat(ev.S("sid"));
                break;
            case "unapplied":
                prompt.Text=ev.S("text")+(prompt.Text==""?"":"\n\n"+prompt.Text);
                Flash("No remaining tool round. Your instruction is back in the composer.");break;
            case "budget":
                if(HasSnapshot()&&sid==ev.S("sid")&&replayMid==ev.N("mid")){
                    shadow=ev;if(panelType=="Inspector"&&inspectorMode=="Lab"&&labPage=="Pulse")Inspector();
                }
                break;
            case "lab_rows":
                labRows=ev;if(panelType=="Inspector"&&inspectorMode=="Lab"&&labPage is "Compare" or "Branches")Inspector();break;
            case "compare_result":
                comparison=ev;if(panelType=="Inspector"&&inspectorMode=="Lab"&&labPage=="Compare")Inspector();break;
            case "empty":
                loading=ready=false;selected="";profileLabel.Text="";modelName.Text="Choose a model";
                emptyTitle.Text="Choose your first model";firstRun.Visibility=Visibility.Visible;
                UpdateStatus();break;
            case "config":
                modelFolder=ev.S("model_folder");
                cfg=ev.At("settings");models=ev.At("models");enabled=ev.At("tools");schemaChars=(int)ev.N("schema_chars");customOptions=ev.Items("custom_options");customName=ev.S("custom");RefreshControls();
                if(panelType=="Models")Models();
                if(panelType=="Inspector")Inspector();
                break;
            case "bench_progress":
            case "bench_done":
                OnBenchmark(ev);break;
            case "calibrating":
                tuning=true;ready=false;loading=true;tuneProgress=ev;UpdateStatus();
                if(panelType=="Inspector"&&inspectorMode=="Tune")Inspector();
                break;
            case "forecast":forecastData=ev;if(Paired&&!orbitPaused)UpdateField();break;
            case "routes":routes=ev;if(!Paired&&!orbitPaused)UpdateField();break;
            case "snapshot":SnapshotEvent(ev);break;
            case "reconstruction":ReceiveReplay(ev);break;
            case "replay_idle":ReplayIdle();break;
            case "lens":RecordSample(ev.At("sample"));break;
            case "branch_text":
                if(forking){branchBuffer+=ev.S("text");branchPreview.Text=branchBuffer;}
                break;
            case "model":
                ExpireSnapshot();supportsAfter=ev.B("supports_after");capture=ev.S("capture","Ambient");lensCompatible=ev.B("compatible");
                requestedLayer=(int)ev.N("layer",-1);requestedHead=(int)ev.N("head");
                RefreshControls();
                if(firstRun.Visibility==Visibility.Visible && ev.S("state")=="ready"){
                    firstRun.Visibility=Visibility.Collapsed;emptyTitle.Text="What’s on your mind?";
                }
                tuning=false;routes=forecastData=frozenSnapshot=default;orbitPaused=showRaw=simMode=false;
                expertStats=default;instanceInfo=ev.At("info");selected=ev.S("profile");modelName.Text=ev.S("model");
                profileLabel.Text=capture!="Ambient"?capture.ToUpperInvariant():selected.StartsWith("Custom ")||selected is "Standard" or "Fast" or "Balanced" or "DSpark" or "Rewrite" or "Echo" or "Sprint" or "Expert" or "Qwen4 Demand" or "Qwen4 Stream" or "Qwen4 Stream+" or "Qwen3-VL Echo" or "Qwen4 Forecast" or "Qwen3.8 Fast" or "Qwen3.8 Edit" or "Qwen3.8 Focus" or "Qwen3.8 MTP" or "Forecast"? selected.Split(' ').Last().ToUpperInvariant():"";
                capacity=(int)(instanceInfo.N("context")>0?instanceInfo.N("context"):ev.N("context"));loading=ev.S("state")=="loading";ready=ev.S("state")=="ready";lastError=ev.S("error");
                UpdateStatus();if(panelType=="Inspector"&&inspectorMode!="Tokens")Inspector();if(lastError!="")Flash(lastError);break;
            case "cache":
                expertStats=ev.At("sample");
                if(panelType=="Inspector"&&inspectorMode=="Speed")Inspector();
                break;
            case "history":
                if(ev.S("query")==search.Text.Trim())UpdateHistory(ev.At("rows"));
                break;
            case "deleted":labRows=comparison=default;if(panelType=="Inspector"&&inspectorMode=="Lab")OpenLab(labPage);if(replaySid==ev.S("sid"))ExpireSnapshot();if(sid==ev.S("sid"))NewChat();break;
            case "session":sid=ev.At("session").S("id");break;
            case "chat":
                if(busy)return;
                ClearConversation();
                var chat=ev.At("chat");sid=chat.S("id");title.Text=chat.S("title");used=(int)chat.N("last_prompt_tokens");
                SetEmpty(false);
                if(chat.S("summary")!="")timeline.Children.Add(Fold("Earlier context",chat.S("summary")));
                foreach(var m in chat.Items("messages"))ShowMessage(m);
                UpdateStatus();stuckBottom=true;BottomScroll();worker.Send(new{op="history",query=search.Text.Trim()});break;
            case "user":pendingDraft=null;pendingFiles=[];pendingNames=[];ShowMessage(ev.At("message"));BottomScroll();worker.Send(new{op="history",query=search.Text.Trim()});break;
            case "start":
                ExpireSnapshot();
                viewMid=-1;liveSamples.Clear();livePaint=null;
                if(panelType=="Inspector"&&inspectorMode is "Lens" or "Lab")Inspector();
                live.Clear();reason.Clear();
                streamed=Selectable("");streamed.Visibility=Gone;
                think=Txt("Working",14,Dim);
                waiting=Row(Signal(!flux.Quiet),think.Space(10)).Space(0,12);
                stream=Col(Signature(),waiting,streamed.Space(0,7)).Space(0,8,0,12);
                timeline.Children.Add(stream);BottomScroll();break;
            case "content":
                if(sendToContent<0&&ev.S("text")!="")sendToContent=watch.Elapsed.TotalSeconds;
                RecordFlow(ev.S("text"),false);live.Append(ev.S("text"));streamDirty=true;break;
            case "reasoning":RecordFlow(ev.S("text"),true);reason.Append(ev.S("text"));streamDirty=true;break;
            case "status":runningText.Text=ev.S("text");break;
            case "assistant":
                if(inspectorMode=="Lab"&&labPage is "Compare" or "Branches")worker.Send(new{op="lab_list"});
                ClearStream();ShowMessage(ev.At("message"));
                if(panelType=="Inspector")Inspector();
                BottomScroll();break;
            case "tool_call":timeline.Children.Add(Fold("Using "+ev.S("name"),ev.At("args").ToString()));BottomScroll();break;
            case "checkpoint":checkpoint=ev;if(panelType=="Tools"){PanelBase("Tools");Tools();}break;
            case "undo_done":
                if(ev.B("reset"))checkpoint=default;else{ClosePanel();Flash("Selected edits undone");}break;
            case "tool_result":
                ShowMessage(ev.At("message"));BottomScroll();break;
            case "approval":Approve(ev);break;
            case "compacted":timeline.Children.Add(Fold("Earlier context condensed",ev.S("summary")));break;
            case "memory_saved":Flash("Saved to memory");break;
            case "memory":MemoryPanel(ev);break;
            case "done":
                completedTurn=ev.B("completed");sendToDone=watch.Elapsed.TotalSeconds;delivery.Advance(watch.ElapsedMilliseconds);watch.Stop();
                used=(int)ev.At("context").N("used");title.Text=ev.S("title");
                if(cfg.B("speak_replies")&&!ev.B("stopped")&&ev.S("reply")!="")Speak(ev.S("reply"));
                break;
            case "idle":
                if(stream!=null&&live.Length==0&&reason.Length==0)ClearStream();
                bool wasFork=forking;
                forking=false;busy=false;streamDirty=false;stream=null;runningText.Visibility=Gone;UpdateStatus();if(panelType=="Inspector"&&(wasFork||inspectorMode is "Speed" or "Tune" or "Lens" or "Lab"))Inspector();RestoreQueue(completedTurn);
                if(search.Text!="")worker.Send(new{op="history",query=search.Text.Trim()});
                break;
            case "error":
                completedTurn=false;
                if(busy&&pendingDraft!=null){
                    prompt.Text=(pendingDraft+" "+prompt.Text).TrimEnd();
                    files.InsertRange(0,pendingFiles);filenames.InsertRange(0,pendingNames);FileChips();
                    pendingDraft=null;pendingFiles=[];pendingNames=[];
                }
                if(busy){PaintStream();timeline.Children.Add(Para(ev.S("error"),14,Accent).Space(0,6,0,18));BottomScroll();}
                else Flash(ev.S("error"));break;
            case "notice":Flash(ev.S("text"));break;
            case "trace":
                if(!forking&&panelType=="Inspector"&&ev.S("sid")==sid&&ev.N("mid")==traceId&&(!busy||inspectorMode=="Tokens")){
                    prismReplay=ev.B("replay");
                    if(inspectorMode=="Lens")RenderLens(ev.At("trace"),prismReplay);
                    else if(inspectorMode=="Tokens")RenderTrace(ev.At("trace"));
                }
                break;
            case "export":
                var format=ev.S("format");
                SaveText(ev.S("data"),format=="memory"?"Aperture memory.json":"Aperture conversation."+format);break;
            case "download":
                var path=ev.S("path");var f=new SaveFileDialog{FileName=Path.GetFileName(path).Substring(17)};
                if(f.ShowDialog(this)==true)Try(()=>File.Copy(path,f.FileName,true));break;
            case "field":frame=ev.At("frame");flux.Modulate(frame);if(simMode||!instanceInfo.B("routes"))UpdateField();break;
        }
    }
    void BottomScroll(){if(stuckBottom)Dispatcher.BeginInvoke(DispatcherPriority.Loaded,()=>{if(stuckBottom)scroll.ScrollToEnd();});}
    FrameworkElement waiting;
    void ClearStream(){
        if(stream!=null)timeline.Children.Remove(stream);
        stream=null;streamDirty=false;
    }
    void PaintStream(){
        UpdatePlot();
        if(!busy||stream==null)return;
        if(streamDirty){
            if(live.Length>0){streamed.Visibility=On;streamed.Text=live.ToString();}
            waiting.Visibility=live.Length==0?On:Gone;
            think.Text=reason.Length>0?"Thinking":"Working";
            streamDirty=false;BottomScroll();
        }
        runningText.Text=$"Generating   ·   {watch.Elapsed.TotalSeconds:0.0} s     /     Esc to stop";
    }
    TextBox Selectable(string text,bool mono=false){
        var box=Input(text,true);box.IsReadOnly=true;box.FontSize=mono?13:16;box.Padding=new(0);
        box.FontFamily=new(mono?Mono:Sans);box.Background=Brushes.Transparent;box.IsReadOnlyCaretVisible=false;
        box.VerticalScrollBarVisibility=ScrollBarVisibility.Disabled;box.IsTabStop=false;
        TextBlock.SetLineHeight(box,mono?20:25);
        return box;
    }
    UIElement Signature()=>Lockup(true).Place(UI.Left);
    void ShowMessage(JsonElement m){
        if(m.ValueKind!=JsonValueKind.Object)return;
        var body=m.S("content");var meta=m.At("meta");
        if(m.S("role")=="user"){
            toolTimes.Clear();
            var msg=Col();
            foreach(var f in meta.Items("attachments"))msg.Children.Add(Txt("↳ "+f.S("name")+(f.B("truncated")?"  (shortened)":""),12,Gold));
            msg.Children.Add(Selectable(m.S("display",body)));
            if(meta.Items("recalled").Length>0){
                var usedNotes=string.Join("  ·  ",meta.Items("recalled").Select(x=>x.S("subject")));
                msg.Children.Add(Para("Recalled   "+usedNotes,11,Gold).Space(0,9));
            }
            var box=Box(msg,Card,18,14,"#39383B");box.MaxWidth=570;
            box.Padding=new(17,12,17,12);box.CornerRadius=new(18,18,5,18);
            box.Background=Blend("#2E2D30","#28282B",65);
            timeline.Children.Add(box.Place(Right).Space(36,7,0,25));return;
        }
        if(m.S("role")=="tool"){
            if(meta.N("tool_wall_ms")>0)toolTimes.Add((m.S("name"),meta.N("tool_wall_ms")));
            var section=Col(Fold(m.S("name","Tool")+"  /  "+(meta.B("denied")?"Declined":"Result"),body));
            try{
                var res=JsonSerializer.Deserialize<JsonElement>(body);
                if(res.S("download_id")!="")section.Children.Add(Btn("Save "+res.S("name"),()=>worker.Send(new{op="file",id=res.S("download_id")})));
            }catch(JsonException){}
            timeline.Children.Add(section);return;
        }
        if(m.S("role")!="assistant")return;
        var st=meta.At("stats");latest=st;if(st.ValueKind==JsonValueKind.Object)measurements.Add(st);
        var container=Col(Signature()).Space(0,8,0,21);
        var thinking=m.S("reasoning");
        if(thinking!="")container.Children.Add(Fold("Reasoning",thinking));
        if(body!="")container.Children.Add(Formatted(body));
        foreach(var call in m.Items("tool_calls"))container.Children.Add(Txt("Tool  /  "+call.At("function").S("name"),12,Gold));
        int mid=(int)m.N("id"),total=(int)st.N("completion_tokens");
        var buttons=Row();
        if(body!=""){
            buttons.Children.Add(Small("\uE8C8","Copy answer",()=>Copy(body),Sub,14));
            buttons.Children.Add(Small("\uE767","Read aloud / stop",()=>Speak(body),Sub,15));
        }
        if(HasSnapshot()&&mid==replayMid)
            buttons.Children.Add(replayShortcut=Btn(Txt("Replay",12,Jade),()=>{
                if(HasSnapshot()&&mid==replayMid)PickReplay();else Flash("Only the most recent completed turn can be replayed.");
            },"Replay this turn"));
        if(st.N("recorded_tokens")>0){
            traces.Add((mid,total));
            if(st.N("attention_samples")>0)
                buttons.Children.Add(Btn(Txt("Arcs",12,Jade),()=>{
                    if(!Safe())return;
                    viewMid=mid;inspectorMode="Lens";
                    if(panelType=="Inspector")Inspector();else OpenPanel("Inspector");
                },"Attention arcs"));
            buttons.Children.Add(Btn(Row(Icon("\uE9D9",14,Accent),Txt("Inspect",12,Accent).Space(6)),()=>ShowTrace(mid,total)));
        }else if(st.At("recorded_tokens").ValueKind==JsonValueKind.Number)
            buttons.Children.Add(Txt("No scores returned",11,Sub));
        string summary=total>0?$"{st.N("tokens_per_second"):0.#} tok/s   ·   {total:N0} tokens   ·   {st.N("first_token_seconds"):0.00}s to first":"";
        if(st.S("finish_reason")=="stopped")summary+="   ·   Stopped";
        if(st.S("finish_reason")=="length")summary+="   ·   Limit reached";
        var foot= new DockPanel(); DockPanel.SetDock(buttons,Dock.Right);foot.Children.Add(buttons);
        var info=Txt(summary,12,Dim);info.ToolTip=summary;foot.Children.Add(info);
        container.Children.Add(foot.Space(0,8));timeline.Children.Add(container);
        if(busy)container.BeginAnimation(OpacityProperty,new DoubleAnimation(.45,1,TimeSpan.FromMilliseconds(170)));
    }
    void Copy(string text)=>Try(()=>{Clipboard.SetText(text);Flash("Copied");});
    FrameworkElement Fold(string heading,string content){
        var area=Box(Scroll(Selectable(content,true)),Rail,9,11);area.MaxHeight=250;area.Visibility=Gone;
        var icon=Icon("\uE76C",11);
        var toggle=Btn(Row(icon,Txt(heading,13,Dim).Space(9)),()=>{
            area.Visibility=area.Visibility==On?Gone:On;icon.Text=area.Visibility==On?"\uE70D":"\uE76C";
        }).Place(UI.Left);
        return Col(toggle,area).Space(0,5,0,4);
    }
    FrameworkElement Formatted(string text){
        var body=Col();
        foreach(var (segment,index) in text.Replace("\r\n","\n").Split("```").Select((s,i)=>(s,i))){
            if(index%2==1){
                int split=segment.IndexOf('\n');
                var code=(split<0?segment:segment[(split+1)..]).TrimEnd();
                var head=Layer(Txt(split>0?segment[..split]:"Code",12,Dim,false,Mono).Place(UI.Left),Small("\uE8C8","Copy code",()=>Copy(code),Dim,14).Place(Right));
                body.Children.Add(Box(Col(head,Selectable(code,true)),Rail,11,14,Line).Space(0,9,0,9));continue;
            }
            var doc=new FlowDocument{PagePadding=new(0),FontFamily=new(Sans),FontSize=16,Foreground=Paint(Ink),LineHeight=25};
            var viewer=new RichTextBox(doc){IsReadOnly=true,Background=Brushes.Transparent,BorderThickness=new(0),Padding=new(0),IsTabStop=false,
                VerticalScrollBarVisibility=ScrollBarVisibility.Disabled,HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled};
            foreach(var line in segment.Trim().Split('\n')){
                var part=line.TrimStart();
                var p=new Paragraph{Margin=new(0,0,0,part.Length==0?9:2)};
                if(part.Length==0){p.LineHeight=1;}
                if(Regex.IsMatch(part,@"^#{1,5} ")){
                    p.FontWeight=FontWeights.SemiBold;p.FontSize=part.StartsWith("# ")?23:18;p.LineHeight=30;
                    p.Margin=new(0,9,0,4);part=part.TrimStart('#',' ');
                }else if(part.StartsWith("- ")||part.StartsWith("* ")){part="•   "+part[2..];p.Margin=new(10,3,0,2);}
                foreach(string atom in Regex.Split(part,@"(\*\*[^*]+\*\*|`[^`]+`)")){
                    if(atom.StartsWith("**")&&atom.Length>=5&&atom.EndsWith("**"))p.Inlines.Add(new Bold(new Run(atom[2..^2])));
                    else if(atom.StartsWith('`')&&atom.EndsWith('`')&&atom.Length>2)p.Inlines.Add(new Run(atom[1..^1]){FontFamily=new(Mono),FontSize=14,Foreground=Paint("#FFAC86"),Background=Paint(Card)});
                    else p.Inlines.Add(new Run(atom));
                }
                doc.Blocks.Add(p);
            }
            if(segment.Trim()!="")body.Children.Add(viewer.Space(0,8));
        }
        return body;
    }
    void StopVoice(){try{voice?.Speak("",3);}catch{}}
    void Speak(string body){
        Try(()=>{
            voice??=Activator.CreateInstance(Type.GetTypeFromProgID("SAPI.SpVoice",true));
            if(voice.Status.RunningState==2){StopVoice();return;}
            voice.Speak(body,1|16);
        });
    }
    void Approve(JsonElement ev){
        var dlg=new Window{Title="Aperture  /  Tool approval",Owner=this,Width=580,Height=475,WindowStartupLocation=WindowStartupLocation.CenterOwner,Background=Paint(Ground),Foreground=Paint(Ink)};
        var opts=Row(Btn("Decline",()=>dlg.DialogResult=false,null,Card),Btn(Txt("Allow once",14,Ground,true),()=>dlg.DialogResult=true,null,Accent).Space(10)).Place(Right);
        dlg.Content=Rows("a * a",Txt("Allow "+ev.S("name")+"?",22,Ink,true).Space(0,0,0,16),
            Scroll(Selectable(JsonSerializer.Serialize(new{arguments=ev.At("args"),preview=ev.At("preview")},new JsonSerializerOptions{WriteIndented=true}),true)).Space(0,0,0,16),opts).Space(24,24,24,24);
        var allow=dlg.ShowDialog()==true;
        worker.Send(new{op="decision",id=ev.S("id"),allow});
    }
}
