using static System.Math;
namespace Aperture;

// A projected bundle of filaments. The twelve CPU cavity energies drive the breathing modes.
// Draw to one bounded surface, never one WPF element per particle.
sealed class Flux : Image {
    const int W=1200,H=476, Tracks=116, Steps=966;
    readonly WriteableBitmap bitmap=new(W,H,96,96,PixelFormats.Bgra32,null);
    readonly int[] pixels=new int[W*H];
    readonly float[] light=new float[W*H], haze=new float[W*H], stars=new float[W*H];
    readonly int[] ramp=new int[4096];
    readonly double[] modes=new double[12];
    static readonly (double Sin,double Cos)[] ring=Enumerable.Range(0,Tracks).Select(k=>SinCos(2*PI*k/(Tracks-1.0))).ToArray();
    double time, tx,ty,x,y;
    bool running;
    readonly DispatcherTimer pulse;
    public bool Quiet;
    public Flux(){
        Source=bitmap;Stretch=Stretch.Uniform;MaxHeight=280;
        var rng=new Random(8225);
        for(int i=0;i<2000;i++){
            int u=(int)(W*(rng.NextDouble()*.95+.025)),v=(int)(H*rng.NextDouble());
            double edge=Max(0,1-Pow((u-600)/580.0,2)-Pow((v-238)/236.0,2));
            var strength=(float)(edge*Pow(rng.NextDouble(),3)*.8);
            stars[v*W+u]=strength;
            if(i%24==0&&v>2&&v<H-3){
                for(int j=-2;j<=2;j++){
                    stars[(v+j)*W+u]=stars[v*W+u+j]=strength*1.6f/(Abs(j)+1);
                }
            }
        }
        for(int i=0;i<ramp.Length;i++){
            double z=i/210.0;
            int r=(int)(18+237*(1-Exp(-1.46*z)));
            int g=(int)(18+78*(1-Exp(-.78*z))+145*(1-Exp(-.18*z)));
            int b=(int)(20+31*(1-Exp(-1.1*z))+158*(1-Exp(-.09*z)));
            ramp[i]=unchecked((int)0xff000000)|(r<<16)|(g<<8)|b;
        }
        MouseMove+=(_,e)=>{tx=(e.GetPosition(this).X/ActualWidth-.5)*2;ty=e.GetPosition(this).Y/ActualHeight-.5;};
        MouseLeave+=(_,_)=>tx=ty=0;
        pulse=Clock(44,Frame);
        IsVisibleChanged+=(_,_)=>{if(IsVisible){pulse.Start();Frame();}else pulse.Stop();};
    }
    public void Modulate(JsonElement frame){
        var arr=frame.Items("vessel_energy");
        for(int i=0;i<arr.Length&&i<12;i++)modes[i]=Clamp((arr[i].GetDouble()-.166)*10,-.15,.15);
    }
    async void Frame(){
        if(!IsVisible||running||Window.GetWindow(this)?.WindowState==WindowState.Minimized||(Quiet&&time>0))return;
        running=true;
        time+=.022;
        x+=(tx-x)*.08;y+=(ty-y)*.08;
        await Task.Run(Draw);
        bitmap.WritePixels(new(0,0,W,H),pixels,W*4,0);
        running=false;
    }
    void Plot(double u,double v,float strength){
        int a=(int)u,b=(int)v;
        if((uint)a>=W-1||(uint)b>=H-1)return;
        int i=b*W+a;
        float fx=(float)(u-a),fy=(float)(v-b);
        light[i]+=(1-fx)*(1-fy)*strength;
        light[i+1]+=fx*(1-fy)*strength;
        light[i+W]+=(1-fx)*fy*strength;
        light[i+W+1]+=fx*fy*strength;
    }
    void Draw(){
        Array.Copy(stars,light,light.Length);
        Array.Clear(haze);
        double t=time;
        for(int j=0;j<=Steps;j++){
            double a=2*PI*j/Steps;
            var (sa,ca)=SinCos(a);
            double warp=Sin(2*a+.52*Sin(t*.7)),phase=3*a+t*.5;
            double h=Cos(phase)*.13+Sin(a*2+t*.64)*.17;
            double cx=600+ca*(310+27*Sin(3*a+t*.41))+sa*32*Sin(t*.6)+x*sa*21;
            double cy=239+sa*54+warp*60-ca*46+9*Sin(phase)+sa*y*31;
            double tilt=2*a+.52*Sin(3*a+t*.3)+t*.45;
            var (sn,cs)=SinCos(tilt);
            double px=0,py=0;
            for(int k=0;k<Tracks;k++){
                double f=k/(Tracks-1.0),ang=2*PI*f;
                double s=ring[k].Sin,c=ring[k].Cos;
                double delta=Sin(ang*3+phase+t*.42);
                double radial=1+.17*delta+h+modes[k%12]*.14;
                double u=c*radial*103, v=s*radial*44;
                double radius=u*cs-v*sn;
                double rx=cx+ca*radius*1.13+v*.4;
                double ry=cy+(u*sn+v*cs)*.655+radius*sa*.29;
                float opacity=(float)(.115+.36*Pow(.5+.5*Cos(ang*4+phase),2)+.17*(1+sa));
                if(k%13==0)opacity*=2.4f;
                if(k%23==0)opacity*=1.8f;
                // Subpixel samples along the ring keep the high density folds continuous.
                Plot(rx,ry,opacity);
                if(k>0&&j%14==0)Plot((rx+px)*.5,(ry+py)*.5,opacity*.34f);
                if(k%5==0){
                    double p=Sin(9*a+3*ang+t*2);
                    Plot(rx+(rx-cx)*.3*p,ry+(ry-cy)*.36*p,.23f);
                }
                px=rx;py=ry;
            }
        }
        // Short horizontal and vertical blur for the low-frequency bloom.
        for(int v=0;v<H;v++){
            int idx=v*W;float sum=0;
            for(int u=12;u<W;u++){
                sum+=light[idx+u];if(u>=25)sum-=light[idx+u-25];
                haze[idx+u-12]=sum*.04f;
            }
        }
        for(int v=0;v<H;v++){
            for(int u=0;u<W;u++){
                int i=v*W+u;
                float z=light[i],g=haze[i];
                if(v>=18&&v<H-18)g=(g+haze[i-W*4]+haze[i+W*4]+haze[i-W*9]+haze[i+W*9]+haze[i-W*16]+haze[i+W*16])*.143f;
                float intensity=(z*1.7f+g*.71f)*Min(1,Min(v,H-v)*.04f);
                pixels[i]=ramp[Clamp((int)(intensity*230),0,4095)];
            }
        }
    }
}

// Query the existing NVIDIA driver directly, without launching nvidia-smi in a timer.
sealed class Device : IDisposable {
    [DllImport("nvml.dll")] static extern int nvmlInit_v2();
    [DllImport("nvml.dll")] static extern int nvmlShutdown();
    [DllImport("nvml.dll")] static extern int nvmlDeviceGetHandleByIndex_v2(uint index,out IntPtr dev);
    [DllImport("nvml.dll")] static extern int nvmlDeviceGetMemoryInfo(IntPtr dev, out Memory mem);
    [DllImport("nvml.dll")] static extern int nvmlDeviceGetName(IntPtr dev, System.Text.StringBuilder text,uint len);
    [DllImport("nvml.dll")] static extern int nvmlDeviceGetUtilizationRates(IntPtr dev,out Rates util);
    [StructLayout(LayoutKind.Sequential)] struct Memory {public ulong total,free,used;}
    [StructLayout(LayoutKind.Sequential)] struct Rates {public uint gpu,mem;}
    IntPtr dev;
    bool init;
    public string Name="Local runtime";
    public Device(){
        try{
            if(nvmlInit_v2()!=0)return;
            init=true;
            if(nvmlDeviceGetHandleByIndex_v2(0,out dev)!=0)return;
            var name=new System.Text.StringBuilder(128);
            if(nvmlDeviceGetName(dev,name,128)==0)Name=name.ToString().Replace("NVIDIA GeForce ","");
        }catch{dev=IntPtr.Zero;}
    }
    public (double,double,int) Read(){
        if(dev==IntPtr.Zero||nvmlDeviceGetMemoryInfo(dev,out var m)!=0)return (0,0,0);
        nvmlDeviceGetUtilizationRates(dev,out var r);
        return (m.used/1073741824d,m.total/1073741824d,(int)r.gpu);
    }
    public void Dispose(){if(init)nvmlShutdown();}
}
