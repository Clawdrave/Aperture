using System.Text;
namespace Aperture;

partial class Shell {
    Process microphone;
    Button micButton;
    // System.Speech uses an installed Windows recognizer. It never sends or saves the audio.
    const string SpeechScript = """
        $ErrorActionPreference='Stop'
        [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
        Add-Type -AssemblyName System.Speech
        $recognizer=[System.Speech.Recognition.SpeechRecognitionEngine]::new()
        try {
            $recognizer.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
            $recognizer.SetInputToDefaultAudioDevice()
            $recognizer.BabbleTimeout=[TimeSpan]::FromSeconds(8)
            $answer=$recognizer.Recognize([TimeSpan]::FromSeconds(8))
            if ($answer) { [Console]::Write($answer.Text) }
        } finally { $recognizer.Dispose() }
        """;
    void EndDictation(){
        if(microphone!=null){
            try{if(!microphone.HasExited)microphone.Kill(true);}catch(InvalidOperationException){}
            microphone=null;
            micButton.Content=Icon("\uE720");
            micButton.ToolTip="Dictate locally with Windows Speech";
        }
    }
    async void Dictate(){
        if(microphone!=null){EndDictation();return;}
        StopVoice();
        var info=new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"WindowsPowerShell","v1.0","powershell.exe")){
            UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true, StandardOutputEncoding=Encoding.UTF8
        };
        foreach(var a in new[]{"-NoProfile","-NonInteractive","-Command",SpeechScript})info.ArgumentList.Add(a);
        try{
            using var child=Process.Start(info);
            microphone=child;
            micButton.Content=Icon("\uE71A",16,Accent);
            micButton.ToolTip="Stop dictation";
            Flash("Listening locally… Speak a sentence, then pause.");
            var output=child.StandardOutput.ReadToEndAsync();
            var errors=child.StandardError.ReadToEndAsync();
            using var expiry=new System.Threading.CancellationTokenSource(45000);
            try{await child.WaitForExitAsync(expiry.Token);}
            catch(OperationCanceledException){if(child==microphone)EndDictation();return;}
            if(child!=microphone)return;
            var text=(await output).Trim();
            await errors;
            EndDictation();
            if(child.ExitCode!=0)Flash("Windows Speech is unavailable. Check your installed speech language and microphone access.");
            else if(text=="")Flash("No speech detected.");
            else{
                prompt.Text=(prompt.Text.TrimEnd()+" "+text).TrimStart();
                prompt.CaretIndex=prompt.Text.Length;prompt.Focus();notice.Visibility=Gone;
            }
        }catch(Exception ex){EndDictation();Flash(ex.Message);}
    }
}
