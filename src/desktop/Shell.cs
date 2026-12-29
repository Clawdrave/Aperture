global using Microsoft.Win32;
using System.Windows.Shell;
using System.Windows.Interop;
using System.Windows.Media.Animation;

using System.Text;
using System.Text.Json.Nodes;
using Path=System.IO.Path;
namespace Aperture;

partial class Shell:Window {
    readonly Worker worker=new();
    readonly Device gpu=new();
    readonly Flux flux=new();
    readonly Grid layout=new(), center=new(), rail=new();
    readonly StackPanel history=Col(), timeline=Col(), chips=Col(), actions=Col();
    readonly TextBox prompt=Input("",true), search=Input();
    readonly TextBlock gpuName=Txt("",12,Dim,true),gpuInfo=Txt("",11,Sub,false,Mono), gpuLoad=Txt("",11,Sub,false,Mono);
    readonly TextBlock modelName=Txt("Inkling-2-Mini",14,Ink,true), profileLabel=Txt("",11,Sub,false,Mono),
        status=Txt("Starting engine",12,Dim), context=Txt("64K",11,Sub,false,Mono),
        hint=Txt("Message Aperture…",16,Sub),title=Txt("",13,Dim), banner=Para("",13),
        runningText=Txt("",12,Dim),searchHint=Txt("Search chats",14,Dim),emptyTitle=Txt("What’s on your mind?",39,Ink,false,Serif);
    readonly Border statusDot=Dot(Gold),gpuBar=Box(null,Accent,2),notice=Box(null,Card,10,12,Line);
    readonly ColumnDefinition sidebarCol=new(){Width=new(254)},panelCol=new(){Width=new(0)};
    readonly ScrollViewer scroll;
    readonly Border panel=Box(null,Rail,0);
    readonly List<object> files=[];
    readonly List<string> filenames=[];
    readonly List<(int mid,int total)> traces=[];
    readonly DispatcherTimer filter,toast;
    readonly Button send,scopeButton,toolButton,profileButton,rememberButton;
    Border composer;
    FrameworkElement welcome,footer,topbar,header,stream;
    Grid dock;
    JsonElement cfg,models,latest,frame;
    string sid,selected="Standard",panelType="",lastError="";
    int used,capacity=65536;
    bool busy,ready,loading=true,remember,streamDirty,stuckBottom=true;
    
    Stopwatch watch=new();
    StringBuilder live=new(),reason=new();
    TextBox streamed;
    TextBlock think;
    [DllImport("dwmapi.dll")]static extern int DwmSetWindowAttribute(IntPtr hwnd,int attr,ref int value,int size);
    public Shell(){
        Title="Aperture Lab";Icon=BitmapFrame.Create(new Uri("pack://application:,,,/Aperture.ico"));
        WindowStartupLocation=WindowStartupLocation.CenterScreen;
        Width=Math.Min(1340,SystemParameters.WorkArea.Width*.93);
        Height=Math.Min(880,SystemParameters.WorkArea.Height*.925);
        MinWidth=850;MinHeight=600;
        Background=Paint(Ground);Foreground=Paint(Ink);FontSize=14;FontFamily=new(Sans);
        UseLayoutRounding=true;TextOptions.SetTextFormattingMode(this,TextFormattingMode.Display);
        WindowStyle=WindowStyle.None;
        WindowChrome.SetWindowChrome(this,new WindowChrome{CaptionHeight=0,ResizeBorderThickness=new(6),
            GlassFrameThickness=new(0),CornerRadius=new(10),UseAeroCaptionButtons=false});
        SourceInitialized+=(_,_)=>{int attr=2;DwmSetWindowAttribute(new WindowInteropHelper(this).Handle,33,ref attr,4);};
        layout.Background=Paint(Ground);Content=layout;
        layout.ColumnDefinitions.Add(sidebarCol);
        layout.ColumnDefinitions.Add(new(){Width=new(1,GridUnitType.Star)});
        layout.ColumnDefinitions.Add(panelCol);
        layout.RowDefinitions.Add(new(){Height=new(72)});
        layout.RowDefinitions.Add(new(){Height=new(1,GridUnitType.Star)});
        filter=Clock(190,()=>{filter.Stop();worker.Send(new{op="history",query=search.Text.Trim()});});filter.Stop();
        toast=Clock(4500,()=>{toast.Stop();notice.Visibility=Gone;});toast.Stop();
        scroll=Scroll(timeline);
        scroll.ScrollChanged+=(_,e)=>{if(e.ExtentHeightChange==0)stuckBottom=scroll.ScrollableHeight-scroll.VerticalOffset<55;};
        send=Btn(Icon("\uE74A",17,"#21120B"),Send,"Send  ·  Enter",Accent).Size(40,40);
        scopeButton=Btn(null,ToggleTrace,"Record token scores for new replies");
        rememberButton=Small("\uE734","Remember this exchange",()=>{remember=!remember;RefreshControls();});
        toolButton=Btn(null,()=>OpenPanel("Tools"),"Workspace tools");
        profileButton=Btn(Row(modelName,Icon("\uE70D",11).Space(10)),()=>OpenPanel("Models"),"Model and performance");
        send.Background=Blend("#FFAF78","#FF734B",66);
        BuildSidebar();BuildHeader();BuildChat();
        AutomationProperties.SetAutomationId(prompt,"Prompt");
        AutomationProperties.SetName(prompt,"Message Aperture");
        AutomationProperties.SetAutomationId(send,"Send");
        AutomationProperties.SetAutomationId(profileButton,"Profile");
        AutomationProperties.SetAutomationId(status,"Status");
        AutomationProperties.SetName(search,"Search chats");
        AutomationProperties.SetAutomationId(scopeButton,"RecordTokens");
        Grid.SetColumn(rail,0);Grid.SetRowSpan(rail,2);layout.Children.Add(rail);
        Grid.SetColumn(topbar,1);Grid.SetColumnSpan(topbar,2);layout.Children.Add(topbar);
        Grid.SetColumn(center,1);Grid.SetRow(center,1);layout.Children.Add(center);
        Grid.SetColumn(panel,2);Grid.SetRow(panel,1);layout.Children.Add(panel);
        notice.Child=banner;notice.Place(Mid,UI.Top).Space(15,8,15);notice.MaxWidth=550;notice.Visibility=Gone;
        center.Children.Add(notice);
        worker.Event=Event;
        worker.Error=msg=>Dispatcher.BeginInvoke(()=>{ExpireSnapshot();rebuilding=false;ready=false;busy=loading=false;lastError=msg;UpdateStatus();Flash(msg);});
        Loaded+=(_,_)=>{
            try{worker.Start();flux.Quiet=File.Exists(Path.Combine(Worker.Home,"motion.txt"))&&File.ReadAllText(Path.Combine(Worker.Home,"motion.txt"))=="off";}catch(Exception ex){worker.Error(ex.Message);}
            prompt.Focus();UpdateStatus();UpdateGpu();
            
        };
        Closed+=(_,_)=>{EndDictation();worker.Dispose();gpu.Dispose();StopVoice();};
        SizeChanged+=(_,_)=>Resize();
        StateChanged+=(_,_)=>layout.Margin=WindowState==WindowState.Maximized?new Thickness(7):new Thickness(0);
        PreviewKeyDown+=Shortcut;
        Clock(75,PaintStream);Clock(1700,UpdateGpu);
        RefreshControls();SetEmpty(true);
    }
    void Drag(FrameworkElement bar){
        bar.MouseLeftButtonDown+=(_,e)=>{
            if(e.ChangedButton!=MouseButton.Left)return;
            if(e.ClickCount==2)Maximize();
            else if(e.LeftButton==MouseButtonState.Pressed)DragMove();
        };
    }
    void Maximize()=>WindowState=WindowState==WindowState.Normal?WindowState.Maximized:WindowState.Normal;
    void BuildHeader(){
        var badge=Box(profileLabel.Space(8,3,8,3),"#32251F",6).Space(0,0,13);
        profileLabel.Foreground=Paint("#FFAA7E");
        badge.SetBinding(VisibilityProperty,new System.Windows.Data.Binding("Visibility"){Source=profileLabel});
        var headerRow=Row(Small("\uE700","Toggle sidebar",ToggleSidebar).Space(0,0,3),profileButton,
            badge,Box(null,Line,0).Size(1,16),statusDot.Space(16),status.Space(8));
        var inspect=Btn(Row(Icon("\uE9D9",15,"#FFAB83"),Txt("Inspector",13,Ink).Space(8)),()=>OpenPanel("Inspector"),"Token inspector  ·  Ctrl+I","#222224");
        inspect.BorderBrush=Paint("#38373B");inspect.BorderThickness=new(1);
        header=Small("\uE712","Conversation options",()=>OpenPanel("Conversation")).Space(0,0,10);
        var buttons=Row(header,inspect.Space(0,0,17),Box(null,Line,0).Size(1,17).Space(0,0,8),
            Small("\uE921","Minimize",()=>WindowState=WindowState.Minimized,Dim,12).Size(41,35),
            Small("\uE922","Maximize or restore",Maximize,Dim,12).Size(41,35),
            Small("\uE8BB","Close",Close,Dim,13).Size(41,35));
        var g=Layer(headerRow.Place(UI.Left),buttons.Place(Right)).Space(17,0,8);
        topbar=Layer(Box(g,Ground,0),Rule().Place(Wide,Bottom));
        Drag(topbar);
    }
    void BuildSidebar(){
        rail.Background=Blend("#1E1E20","#171719",90);
        var brandBar=Layer(Lockup().Place(UI.Left).Space(23),Rule().Place(Wide,Bottom));
        brandBar.Background=Brushes.Transparent;Drag(brandBar);
        var start=Entry("\uE710","New chat",NewChat,"Ctrl N",Ink).Space(15,17,15,8);
        start.Height=42;start.Padding=new(13,6,13,6);
        start.Background=Blend("#432A21","#2D2321",13);
        start.BorderBrush=Paint("#5E392B");start.BorderThickness=new(1);
        ((TextBlock)((StackPanel)((Grid)start.Content).Children[0]).Children[0]).Foreground=Paint("#FF966D");
        search.Background=Brushes.Transparent;search.Padding=new(0);search.VerticalContentAlignment=Center;
        searchHint.IsHitTestVisible=false;
        search.TextChanged+=(_,_)=>{searchHint.Visibility=search.Text.Length==0?On:Gone;filter.Stop();filter.Start();};
        var find=Layer(Icon("\uE721",15).Place(UI.Left),Layer(searchHint,search).Space(28,0,29),Small("\uE711","Clear search",()=>search.Clear(),Sub,11).Place(Right).Size(28,28));
        ((Button)find.Children[2]).Visibility=Gone;
        search.TextChanged+=(_,_)=>find.Children[2].Visibility=search.Text.Length==0?Gone:On;
        find.Size(double.NaN,36).Space(29,0,13);
        var recents=Col(start,find,Rule().Space(23,13,23,0),Txt("Recent chats",12,Sub,true).Space(28,18,0,9));
        var memory=Entry("\uE8F1","Memory",()=>OpenPanel("Memory"));
        var settings=Entry("\uE713","Settings",()=>OpenPanel("Settings"),"Ctrl ,");
        gpuName.Text=gpu.Name;
        gpuBar.HorizontalAlignment=UI.Left;
        gpuBar.Background=Blend("#CE6548","#FFB176");
        var meter=Layer(Box(null,"#3E3835",2),gpuBar).Size(double.NaN,4).Space(0,12,0,9);
        var gpuBlock=Box(Col(Layer(gpuName.Place(UI.Left),gpuLoad.Place(Right)),meter,gpuInfo),Surface,13,14,"#343234").Space(0,13,0,16);
        gpuBlock.Background=Blend("#242426","#202023",60);
        gpuBlock.ToolTip="Live NVIDIA utilization and total graphics memory in use";
        var transfers=new System.Windows.Controls.Primitives.UniformGrid{Columns=2,Rows=1};
        foreach(var pair in new[]{("Import","\uE8E5"),("Export","\uE896")}){
            var b=Btn(Row(Icon(pair.Item2,14,Dim),Txt(pair.Item1,13,Dim).Space(9)),
                ()=>{if(pair.Item1=="Import")Import();else OpenPanel("Export");},pair.Item1);
            b.HorizontalContentAlignment=UI.Left;b.Height=38;
            transfers.Children.Add(b);
        }
        var bottom=Col(transfers,Rule().Space(9,7,9,9),memory,settings,gpuBlock).Space(16,8,16,0);
        var list=Scroll(history).Space(15,0,6);
        rail.Children.Add(Rows("72 a * a",brandBar,recents,list,bottom));
        rail.Children.Add(Box(null,Line,0).Size(1,double.NaN).Place(Right,VerticalAlignment.Stretch));
    }
    void BuildChat(){
        prompt.Background=Brushes.Transparent;prompt.Padding=new(0);prompt.FontSize=16;prompt.MinHeight=45;prompt.MaxHeight=160;
        prompt.TextChanged+=(_,_)=>hint.Visibility=prompt.Text.Length==0?On:Gone;
        prompt.PreviewKeyDown+=(_,e)=>{if(e.Key==Key.Enter&&Keyboard.Modifiers!=ModifierKeys.Shift){e.Handled=true;if(!busy)Send();else if(Keyboard.Modifiers==(ModifierKeys.Control|ModifierKeys.Shift))Steer();else if(Keyboard.Modifiers==ModifierKeys.Control)QueueText();else Flash("Ctrl+Enter queues a text follow-up. Esc stops this reply.");}};
        prompt.GotKeyboardFocus+=(_,_)=>composer.BorderBrush=Blend("#8B5943","#4D4646",22);
        prompt.LostKeyboardFocus+=(_,_)=>composer.BorderBrush=Paint("#434346");
        hint.IsHitTestVisible=false;
        var input=Layer(hint.Place(UI.Left,UI.Top).Space(2,1),prompt).Space(10,8,8,9);
        var l=Row(Small("\uE710","Attach files  ·  Ctrl+O",PickFiles,Ink,18),toolButton,scopeButton,rememberButton).Place(UI.Left);
        micButton=Small("\uE720","Dictate locally with Windows Speech",Dictate);
        var r=Row(context.Space(0,0,8),micButton.Space(0,0,8),send).Place(Right);
        composer=Box(Col(chips,input,Layer(l,r)),Surface,22,12,"#494549");
        composer.Background=Blend("#28282B","#212124",90);
        composer.Effect=new System.Windows.Media.Effects.DropShadowEffect{Color=Colors.Black,Direction=270,ShadowDepth=6,BlurRadius=24,Opacity=.20};
        composer.MouseLeftButtonDown+=(_,_)=>prompt.Focus();
        composer.AllowDrop=true;composer.Drop+=(_,e)=>{if(e.Data.GetData(DataFormats.FileDrop) is string[] a)Attach(a);};
        composer.PreviewDragOver+=(_,e)=>{if(e.Data.GetDataPresent(DataFormats.FileDrop)){e.Effects=DragDropEffects.Copy;e.Handled=true;}};
        var suggestions=Row(Suggest("\uE945","Brainstorm","Help me brainstorm ideas for "),
            Suggest("\uE943","Write code","Write a program that "),Suggest("\uE8A5","Analyze a file",""));
        footer=suggestions.Place(Mid).Space(0,18,0,1);
        emptyTitle.HorizontalAlignment=Mid;
        emptyTitle.Inlines.Clear();
        emptyTitle.Inlines.Add("What’s on your ");
        emptyTitle.Inlines.Add(new System.Windows.Documents.Run("mind?"){FontStyle=FontStyles.Italic});
        welcome=Col(flux.Place(Wide),emptyTitle.Space(0,8,0,14),FirstRun());
        dock=Rows("a a a a",welcome,actions,composer,footer);dock.MaxWidth=792;
        dock.Margin=new(32,0,32,18);
        var transcript=Rows("*",scroll).Space(32,0,26,0);
        transcript.MaxWidth=808;transcript.Visibility=Gone;
        center.Children.Add(transcript);
        center.Children.Add(dock);
        timeline.Margin=new(8,27,10,18);
        queueBtn=Btn("Follow-up queued   ·   Edit",()=>RestoreQueue());
        queueBtn.Visibility=Gone;queueBtn.HorizontalAlignment=UI.Left;
        actions.Children.Add(queueBtn);
        actions.Children.Add(runningText.Space(7,6,0,9));
        runningText.Visibility=Gone;
    }
    Button Suggest(string code,string name,string text){
        var b=Btn(Row(Icon(code,14,"#B6B3B0"),Txt(name,13,"#C8C6C3").Space(8)),()=>{
            if(text=="")PickFiles();else {prompt.Text=text;prompt.Focus();prompt.CaretIndex=text.Length;}});
        b.BorderBrush=Paint("#343437");b.BorderThickness=new(1);b.Padding=new(13,8,13,8);
        return b.Space(4,0,4);
    }
    void SetEmpty(bool empty){
        header.Visibility=empty?Gone:On;
        welcome.Visibility=footer.Visibility=empty?On:Gone;
        center.Children[0].Visibility=empty?Gone:On;
        dock.VerticalAlignment=empty?Center:Bottom;
        if(empty)dock.Margin=new(32,0,32,54);else dock.Margin=new(32,0,32,22);
        dock.SizeChanged-=DockChanged;dock.SizeChanged+=DockChanged;DockChanged(null,null);
        Resize();
    }
    void DockChanged(object s,SizeChangedEventArgs e){
        if(center.Children[0].Visibility==On)((FrameworkElement)center.Children[0]).Margin=new(32,0,26,dock.ActualHeight+28);
        else Resize();
    }
    void Resize(){
        if(welcome==null)return;
        if(panelType=="Inspector"&&inspectorMode=="Lens")panelCol.Width=new(Math.Clamp(ActualWidth-490,354,490));
        var w=ActualWidth-sidebarCol.Width.Value-panelCol.Width.Value;
        if(w<520&&panelCol.Width.Value>0&&sidebarCol.Width.Value>0){restoreSide=true;sidebarCol.Width=new(0);w=ActualWidth-panelCol.Width.Value;}
        status.Visibility=w+panelCol.Width.Value<750?Gone:On;
        profileLabel.Visibility=w+panelCol.Width.Value<805||profileLabel.Text==""?Gone:On;
        bool choosing=firstRun.Visibility==On&&center.Children[0].Visibility==Gone;
        composer.Visibility=choosing?Gone:On;
        double h=ActualHeight-dock.Margin.Bottom-(choosing?0:composer.ActualHeight);
        flux.Height=Math.Clamp(h-(choosing?388:263),65,268);
        emptyTitle.FontSize=w<680?32:39;
        context.Visibility=w<610?Gone:On;
        rememberButton.Visibility=w<535?Gone:On;
        if(welcome.Visibility==On){
            footer.Visibility=choosing||w<536||h<362?Gone:On;
            welcome.Visibility=h<198?Gone:On;
        }else if(center.Children[0].Visibility==Gone&&h>=198)welcome.Visibility=On;
    }
    void ToggleSidebar(){
        if(sidebarCol.Width.Value==0&&ActualWidth-panelCol.Width.Value<775){restoreSide=false;ClosePanel();}
        sidebarCol.Width=new(sidebarCol.Width.Value==0?254:0);Resize();
    }
    void UpdateGpu(){
        var (inUse,total,util)=gpu.Read();
        if(total<=0){gpuInfo.Text="Local inference";return;}
        gpuBar.Width=Math.Min(192,192*inUse/total);gpuLoad.Text=util+"%";
        gpuInfo.Text=$"{inUse:0.0} / {total:0} GB VRAM";
    }
    void UpdateStatus(){
        Resize();
        status.Text=benchBusy?"Benchmarking":rebuilding?"Replaying":tuning?"Calibrating":busy?"Generating":loading?"Loading weights":ready?"Ready":"Offline";
        statusDot.Background=Paint(busy?Accent:ready?Jade:Gold);
        status.ToolTip=lastError;
        statusDot.BeginAnimation(OpacityProperty, loading||busy?new DoubleAnimation(.3,1,TimeSpan.FromMilliseconds(690)){
            RepeatBehavior=RepeatBehavior.Forever,AutoReverse=true}:null);
        send.Content=Icon(busy?"\uE71A":"\uE74A",17,"#21120B");
        send.ToolTip=busy?"Stop  ·  Esc":"Send  ·  Enter";
        AutomationProperties.SetName(send,busy?"Stop":"Send");
        send.IsEnabled=!rebuilding&&(busy||ready);
        prompt.IsReadOnly=forking;
        if(micButton!=null)micButton.IsEnabled=!forking;
        hint.Text=forking?"Opening a new branch…":loading?"Write while the model loads…":ready?"Message Aperture…":"Choose a local model above";
        context.Text=used>0?$"{used:N0} / {capacity/1024}K":$"{capacity/1024}K context";
        context.ToolTip="Tokens used / context capacity";
        if(panelType=="Models")Models();
    }
    void UpdateHistory(JsonElement rows){
        history.Children.Clear();
        foreach(var item in rows.EnumerateArray()){
            string id=item.S("id");
            var t=Txt(item.S("title"),13.5,id==sid?Ink:Dim);
            var entry=Btn(t,()=>OpenChat(id),item.S("snippet",item.S("title")),id==sid?"#303033":null);
            AutomationProperties.SetName(entry,item.S("title"));entry.Height=36;entry.HorizontalContentAlignment=UI.Left;
            history.Children.Add(entry.Space(0,0,6,2));
        }
        if(history.Children.Count==0)history.Children.Add(Para(search.Text==""?"Your chats will appear here.":"No matches",13,Sub).Space(12,6,10));
    }
    void RefreshControls(){
        AutomationProperties.SetName(scopeButton,cfg.B("record_tokens")?"Disable token recording":"Enable token recording");
        scopeButton.Content=Row(Icon("\uE9D9",15,cfg.B("record_tokens")?Accent:Dim),Txt("Tokens",13,cfg.B("record_tokens")?Accent:Dim).Space(7));
        scopeButton.Background=Paint(cfg.B("record_tokens")?"#38261F":"Transparent");
        toolButton.Content=Row(Icon("\uE90F",15,cfg.S("tools_mode","off")=="off"?Dim:Gold),Txt("Tools",13,Dim).Space(7));
        if(capture!="Ambient"){
            AutomationProperties.SetName(scopeButton,"Attention capture settings");
            scopeButton.Content=Row(Icon("\uE9D9",15,Jade),Txt(capture,13,Jade).Space(7));
            scopeButton.Background=Paint("#20362F");
            if(capture!="Replay")toolButton.Content=Txt("Tools off",13,Sub);
        }
        rememberButton.Content=Icon(remember?"\uE735":"\uE734",15,remember?Gold:Dim);
    }
    void Flash(string text){banner.Text=text;notice.Visibility=On;toast.Stop();toast.Start();}
    void ToggleTrace(){
        if(capture!="Ambient"){inspectorMode="Lens";if(panelType=="Inspector")Inspector();else OpenPanel("Inspector");return;}
        if(busy){Flash("Finish the reply before changing token recording.");return;}
        var b=!cfg.B("record_tokens");worker.Send(new{op="settings",values=new{record_tokens=b}});
        Flash(b?"Token recording on. Scores, reasoning and control tokens will be stored with new replies.":"Recording off. Existing recordings are still available.");
    }
    void Shortcut(object sender,KeyEventArgs e){
        if(e.Key==Key.Escape){if(benchBusy)StopBenchmark();else if(microphone!=null)EndDictation();else if(busy){RestoreQueue();worker.Send(new{op="stop"});}else ClosePanel();e.Handled=true;}
        if(Keyboard.Modifiers!=ModifierKeys.Control)return;
        switch(e.Key){
            case Key.N:NewChat();break;
            case Key.K:if(sidebarCol.Width.Value==0)ToggleSidebar();search.Focus();search.SelectAll();break;
            case Key.I:OpenPanel("Inspector");break;
            case Key.O:PickFiles();break;
            case Key.OemComma:OpenPanel("Settings");break;
            default:return;
        }e.Handled=true;
    }
}

