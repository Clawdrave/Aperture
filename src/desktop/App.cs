global using System;
global using System.IO;
global using System.Windows;
global using System.Windows.Media;
global using System.Windows.Automation;
global using System.Windows.Controls;
global using System.Windows.Input;
global using System.Windows.Threading;
global using System.Text.Json;
global using System.Collections.Generic;
global using System.Linq;
global using System.Threading.Tasks;
global using System.Diagnostics;
global using System.Runtime.InteropServices;
global using System.Windows.Media.Imaging;
global using static Aperture.UI;
using System.Text;
using System.Reflection;
using System.Security.Cryptography;

namespace Aperture;

public partial class App : Application {
    [DllImport("user32")] static extern bool ShowWindow(IntPtr window,int cmd);
    [DllImport("user32")] static extern bool IsIconic(IntPtr window);
    [DllImport("user32")] static extern bool SetForegroundWindow(IntPtr window);
    System.Threading.Mutex mutex;
    protected override void OnStartup(StartupEventArgs e) {
        base.OnStartup(e);
        mutex = new System.Threading.Mutex(true, @"Local\Aperture.Flow.primary", out var first);
        if(!first){
            foreach(var p in Process.GetProcessesByName("Aperture")){
                if(p.Id==Environment.ProcessId||p.MainWindowHandle==IntPtr.Zero)continue;
                try{if(p.MainModule?.FileName!=Environment.ProcessPath)continue;}catch{continue;}
                if(IsIconic(p.MainWindowHandle))ShowWindow(p.MainWindowHandle,9);
                SetForegroundWindow(p.MainWindowHandle);break;
            }
            Shutdown();return;
        }
        DispatcherUnhandledException += (_,ev)=>{ File.AppendAllText(Path.Combine(Worker.Home,"Aperture-error.log"),ev.Exception.ToString());};
        MainWindow=new Shell(); MainWindow.Show();
    }
}

sealed class Worker : IDisposable {
    [DllImport("kernel32")] static extern IntPtr CreateJobObject(IntPtr attr, string name);
    [DllImport("kernel32")] static extern bool SetInformationJobObject(IntPtr job,int type, IntPtr limits,int size);
    [DllImport("kernel32")] static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32")] static extern bool CloseHandle(IntPtr handle);
    IntPtr job;
    Process proc;
    readonly string socketFile=Path.Combine(Home,Guid.NewGuid().ToString("N")[..12]+".sock");
    bool closing;
    readonly System.Threading.SemaphoreSlim gate=new(1);
    string lastError="";
    public Action<JsonElement> Event;
    public Action<string> Error;
    public static readonly string Home=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"ApertureFlow","Native");
    public void Start(){
        Directory.CreateDirectory(Home);
        var root=AppContext.BaseDirectory;
        var python=Path.Combine(root,"runtime","python.exe");
        var file=Path.Combine(root,"engine.pyz");
        var start=new ProcessStartInfo(python){
            WorkingDirectory=Home,UseShellExecute=false,CreateNoWindow=true,
            RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,
            StandardInputEncoding=new UTF8Encoding(false),StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8
        };
        start.ArgumentList.Add("-I");start.ArgumentList.Add("-B");start.ArgumentList.Add("-X");start.ArgumentList.Add("utf8");start.ArgumentList.Add("-u");start.ArgumentList.Add(file);
        start.Environment["APERTURE_NATIVE_DIR"]=Home;
        start.Environment["APERTURE_ASSETS"]=Path.Combine(AppContext.BaseDirectory,"Aperture-assets");
        start.Environment["APERTURE_NATIVE_SOCKET"]=socketFile;
        start.Environment["APERTURE_DECODER_EXE"]=Path.Combine(root,"Aperture-assets","stock","llama-server.exe");
        start.Environment["APERTURE_SOFTSPACE_STATE"]=Path.Combine(Path.GetDirectoryName(Home),"State");
        // KILL_ON_JOB_CLOSE also releases VRAM if the desktop process crashes.
        job=CreateJobObject(IntPtr.Zero,null);
        var info=Marshal.AllocHGlobal(144);
        try{
            Marshal.Copy(new byte[144],0,info,144); Marshal.WriteInt32(info,16,0x2000);
            if(!SetInformationJobObject(job,9,info,144))throw new IOException("Windows could not create the decoder job.");
        }finally{Marshal.FreeHGlobal(info);}
        proc=Process.Start(start);
        if(!AssignProcessToJobObject(job,proc.Handle)){proc.Kill(true);throw new IOException("Windows could not supervise the decoder.");}
        proc.ErrorDataReceived+=(_,e)=>{ if(e.Data!=null)lastError=e.Data; };
        proc.BeginErrorReadLine();
        _=Task.Run(async()=>{
            try{
                while(await proc.StandardOutput.ReadLineAsync() is string s) {
                    var ev=JsonSerializer.Deserialize<JsonElement>(s);
                    Application.Current?.Dispatcher.BeginInvoke(()=>{if(!closing)Event(ev);});
                }
                if(!closing) Error("The local engine closed. "+lastError);
            }catch(Exception ex){ if(!closing) Error(ex.Message); }
        });
    }
    public async void Send(object request){
        if(proc==null||closing)return;
        await gate.WaitAsync();
        try{await proc.StandardInput.WriteLineAsync(JsonSerializer.Serialize(request));}
        catch(Exception ex){if(!closing) Error(ex.Message);}
        finally{gate.Release();}
    }
    public void Dispose(){
        closing=true;
        try{
            if(proc!=null&&!proc.HasExited){
                proc.StandardInput.WriteLine("{\"op\":\"quit\"}");
                // Time to finish writing the open chat's processed prompt.
                proc.WaitForExit(15000);
            }
        }catch{}
        if(job!=IntPtr.Zero)CloseHandle(job);
        proc?.Dispose();
        // A forced job shutdown can leave a zero-byte AF_UNIX filesystem entry.
        try{File.Delete(socketFile);}catch(IOException){}catch(UnauthorizedAccessException){}
    }
}

static class JsonData {
    public static JsonElement At(this JsonElement e,string k)=> e.ValueKind==JsonValueKind.Object&&e.TryGetProperty(k,out var v)?v:default;
    public static string S(this JsonElement e,string k,string fallback="")=>e.At(k).ValueKind is JsonValueKind.Null or JsonValueKind.Undefined?fallback:e.At(k).ToString();
    public static double N(this JsonElement e,string k,double fallback=0)=>e.At(k).ValueKind==JsonValueKind.Number?e.At(k).GetDouble():fallback;
    public static bool B(this JsonElement e,string k)=>e.At(k).ValueKind==JsonValueKind.True;
    public static JsonElement[] Items(this JsonElement e,string k)=> e.At(k).ValueKind==JsonValueKind.Array?e.At(k).EnumerateArray().ToArray():[];
}

static class UI {
    public const string Ink="#F1EFEA", Dim="#AAA9A7", Sub="#858589", Accent="#FF794F", Line="#303033",
        Ground="#121214", Rail="#19191B", Surface="#222225", Card="#29292C", Jade="#89D4AE", Gold="#E9B86F";
    public const string Mono="Cascadia Mono", Sans="Segoe UI Variable Text", Serif="Georgia";
    public const Visibility Gone=Visibility.Collapsed, On=Visibility.Visible;
    public const HorizontalAlignment Left=HorizontalAlignment.Left,Right=HorizontalAlignment.Right, Mid=HorizontalAlignment.Center, Wide=HorizontalAlignment.Stretch;
    public const VerticalAlignment Center=VerticalAlignment.Center,Top=VerticalAlignment.Top,Bottom=VerticalAlignment.Bottom;
    static readonly Dictionary<string,SolidColorBrush> brushes=new();
    public static SolidColorBrush Paint(string hex){
        if(!brushes.TryGetValue(hex,out var brush)){
            brush=new((Color)ColorConverter.ConvertFromString(hex));brush.Freeze();brushes[hex]=brush;
        }return brush;
    }
    public static TextBlock Txt(string text,double size=14,string color=Ink,bool bold=false,string face=Sans) =>
      new(){Text=text,FontFamily=new(face),FontSize=size,Foreground=Paint(color),FontWeight=bold?FontWeights.SemiBold:FontWeights.Normal,
        TextTrimming=TextTrimming.CharacterEllipsis,VerticalAlignment=Center};
    public static TextBlock Para(string text,double size=14,string color=Dim){
        var t=Txt(text,size,color);t.TextWrapping=TextWrapping.Wrap;t.LineHeight=size*1.48;t.TextTrimming=TextTrimming.None;return t;
    }
    public static TextBlock Label(string text)=>Txt(text,11,Sub,false,Mono).Space(0,16,0,8);
    public static T Space<T>(this T t,double a,double b=0,double c=0,double d=0)where T:FrameworkElement{t.Margin=new(a,b,c,d);return t;}
    public static T Place<T>(this T t,HorizontalAlignment h,VerticalAlignment v=Center)where T:FrameworkElement{t.HorizontalAlignment=h;t.VerticalAlignment=v;return t;}
    public static T Size<T>(this T t,double w,double h)where T:FrameworkElement{t.Width=w;t.Height=h;return t;}
    public static StackPanel Col(params UIElement[] children){var p=new StackPanel();foreach(var c in children)if(c!=null)p.Children.Add(c);return p;}
    public static StackPanel Row(params UIElement[] children){var p=Col(children);p.Orientation=Orientation.Horizontal;return p;}
    public static Grid Layer(params UIElement[] children){var p=new Grid();foreach(var c in children)if(c!=null)p.Children.Add(c);return p;}
    public static Border Box(UIElement child,string bg=Surface,double radius=10,double pad=0,string edge=null)=>
      new(){Child=child,Background=Paint(bg),CornerRadius=new(radius),Padding=new(pad),BorderThickness=new(edge==null?0:1),BorderBrush=edge==null?null:Paint(edge)};
    public static Border Rule()=>Box(null,Line,0).Size(double.NaN,1);
    public static ScrollViewer Scroll(UIElement child)=>new(){Content=child,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,HorizontalScrollBarVisibility=ScrollBarVisibility.Disabled,Focusable=false};
    public static TextBlock Icon(string code,double size=16,string color=Dim)=>Txt(code,size,color,false,"Segoe Fluent Icons");
    public static Button Btn(object body,Action action,string title=null,string bg=null){
        var b=new Button{Content=body,ToolTip=title,FontSize=13};
        if(!string.IsNullOrEmpty(title))AutomationProperties.SetName(b,title);
        if(bg!=null)b.Background=Paint(bg);
        b.Click+=(_,_)=>action();return b;
    }
    public static Button Small(string icon,string title,Action click,string color=Dim,double size=16)=>
      Btn(Icon(icon,size,color),click,title).Size(34,34);
    public static Button Entry(string icon,string name,Action click,string hint="",string color=Dim){
        var b=Btn(Layer(Row(Icon(icon,16,color),Txt(name,14,color).Space(12)),Txt(hint,11,Sub,false,Mono).Place(Right)),click);
        AutomationProperties.SetName(b,name);
        b.HorizontalContentAlignment=Wide;b.Height=39;return b;
    }
    public static Grid Rows(string sizes,params UIElement[] elements){
        var grid=new Grid();
        foreach(var s in sizes.Split(' '))grid.RowDefinitions.Add(new(){Height=s=="*"?new(1,GridUnitType.Star):s=="a"?GridLength.Auto:new(double.Parse(s))});
        for(int i=0;i<elements.Length;i++){if(elements[i]==null)continue;Grid.SetRow(elements[i],i);grid.Children.Add(elements[i]);}return grid;
    }
    public static Border Dot(string color,double size=7)=>Box(null,color,8).Size(size,size).Place(Mid);
    public static TextBox Input(string value="",bool multi=false)=>new(){Text=value,AcceptsReturn=multi,TextWrapping=multi?TextWrapping.Wrap:TextWrapping.NoWrap,
        Padding=new(10,8,10,8),FontSize=14,Background=Paint(Card),VerticalScrollBarVisibility=multi?ScrollBarVisibility.Auto:ScrollBarVisibility.Disabled};
    public static DispatcherTimer Clock(int ms,Action tick){
        var timer=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(ms)};
        timer.Tick+=(_,_)=>tick();timer.Start();return timer;
    }
}

