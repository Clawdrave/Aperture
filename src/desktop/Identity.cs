namespace Aperture;

partial class Shell {
    // Shared optical axis at y=12. The descender of p falls below it.
    static FrameworkElement Wordmark(bool small=false){
        var letters=new Canvas{Width=144,Height=32};
        void PathAt(double left,string path){
            var shape=new System.Windows.Shapes.Path{Data=Geometry.Parse(path),Fill=Paint("#F6F1E9")};
            Canvas.SetLeft(shape,left);letters.Children.Add(shape);
        }
        const string e="M17.6,16.6 H3.7 C4.2,21.9 10.8,23.2 14,19.1 L16.9,20.7 C12.1,28.1 0,24.6 0,15.55 C0,3.35 18.6,3 17.6,16.6 Z M3.8,13.75 H13.95 C13,8 5,7.95 3.8,13.75 Z";
        const string r="M0,7 H3.65 V10.2 Q5.7,6.4 10.8,6.8 V10.6 C6.4,10 3.8,12 3.8,16.2 V24 H0 Z";
        PathAt(0,"M0,24 L9.55,0 H13.6 L23.05,24 H18.8 L16.85,18.8 H6.1 L4.13,24 Z M7.34,15.36 H15.57 L11.5,4.46 Z");
        PathAt(25.35,"M0,7 H3.65 V9.38 C8.5,3.58 18.1,7.02 18.1,15.45 C18.1,23.65 8.8,27.56 3.8,21.78 V31 H0 Z M3.7,15.5 A5.29,5.56 0 1 0 14.28,15.5 A5.29,5.56 0 1 0 3.7,15.5 Z");
        PathAt(45.4,e); PathAt(65.8,r);
        PathAt(77.8,"M3.4,2 H7.2 V7 H12 V10.27 H7.2 V17.8 Q7.2,21.36 12,20.5 V23.94 Q3.4,25.62 3.4,18 V10.27 H0 V7 H3.4 Z");
        PathAt(92.7,"M0,7 H3.8 V16.6 C3.8,22.7 12.2,22.15 12.2,15.9 V7 H16 V24 H12.3 V21.6 C7.55,27.18 0,23.96 0,17.1 Z");
        PathAt(112.55,r);PathAt(124.35,e);
        var mark=new Viewbox{Child=letters,Stretch=Stretch.Uniform,Width=small?70:108,Height=small?16:24,VerticalAlignment=Center};
        mark.RenderTransform=new TranslateTransform(0,small?1.4:2.1);
        return mark;
    }
    static readonly BitmapFrame markBitmap=BitmapDecoder.Create(new Uri("pack://application:,,,/Aperture.ico"),
            BitmapCreateOptions.PreservePixelFormat,BitmapCacheOption.OnLoad).Frames.OrderByDescending(x=>x.PixelWidth).First();
    static FrameworkElement Logo(int size){
        var icon=new Image{Source=markBitmap,Width=size,Height=size,VerticalAlignment=Center};
        // The adjacent vector lettering has no automation peer. Expose the pair once.
        AutomationProperties.SetName(icon,"Aperture");
        AutomationProperties.SetAutomationId(icon,size>22?"ApertureBrand":"ApertureReply");
        RenderOptions.SetBitmapScalingMode(icon,BitmapScalingMode.HighQuality);
        return icon;
    }
    static FrameworkElement Lockup(bool small=false){
        var g=Row(Logo(small?22:34),Wordmark(small).Space(small?8:11));
        g.Height=small?26:40;
        g.VerticalAlignment=Center;
        return g;
    }
    static LinearGradientBrush Blend(string start,string end,double angle=0){
        var b=new LinearGradientBrush(Paint(start).Color,Paint(end).Color,angle);
        b.Freeze();return b;
    }
    static FrameworkElement Signal(bool enabled){
        var bars=Row();
        for(int i=0;i<7;i++){
            var b=Box(null,i<3?Gold:Accent,2).Size(2.5,5).Space(1.45,0,1.45,0);
            b.VerticalAlignment=Center;
            if(enabled)b.BeginAnimation(HeightProperty,new System.Windows.Media.Animation.DoubleAnimation(4,15,
                TimeSpan.FromMilliseconds(380)){BeginTime=TimeSpan.FromMilliseconds(i*92),AutoReverse=true,
                RepeatBehavior=System.Windows.Media.Animation.RepeatBehavior.Forever,
                EasingFunction=new System.Windows.Media.Animation.SineEase{EasingMode=System.Windows.Media.Animation.EasingMode.EaseInOut}});
            bars.Children.Add(b);
        }
        bars.Height=23;return bars;
    }
}
