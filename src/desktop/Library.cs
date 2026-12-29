using System.Net.Http;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Threading;
namespace Aperture;
partial class Shell {
    const string FileName="Inkling-2-Mini-NVFP4.gguf";
    const string DefaultModelUrl="https://huggingface.co/ggml-org/Inkling-2-Mini-GGUF/resolve/0bdc580634ceac4c4d921f452777bf44228de9af/"+FileName;
    const long ExpectedSize=17627963488;
    const string Hash="D4FCAF47C7F3EFBBE057BCF2E516076B7A517017308284B2032C92851EDFBD37";
    string modelFolder="";
    CancellationTokenSource transfer;
    readonly StackPanel firstRun=new(){Width=360,Visibility=Visibility.Collapsed,HorizontalAlignment=HorizontalAlignment.Center};
    readonly TextBlock transferStatus=Para("Opening a GGUF sets its folder as your model library. Your files stay where they are.",13,Dim);
    StackPanel FirstRun(){
        var local=Primary("Open local GGUF…",OpenGguf);
        AutomationProperties.SetName(local,"Open local GGUF");
        var link=Txt("Download Inkling 2 Mini  ·  17.63 GB",14,Jade);
        var download=Btn(link,async()=>{
            if(transfer!=null){transfer.Cancel();return;}
            transfer=new();
            try{
                link.Text="Pause download";
                await FetchModel(transfer.Token);
            }catch(OperationCanceledException){transferStatus.Text="Paused. Download again to resume.";}
            catch(Exception ex){transferStatus.Text=ex.Message;}
            finally{link.Text="Download Inkling 2 Mini  ·  17.63 GB";transfer.Dispose();transfer=null;}
        },"Download GGUF from Hugging Face");
        firstRun.Children.Add(Col(transferStatus,local,download.Space(0,6),Txt("ggml-org   /   NVFP4   ·   Hugging Face",12,Sub).Place(Mid)));
        Closed+=(_,_)=>transfer?.Cancel();
        return firstRun;
    }
    void ChooseFolder(){
        if(loading||!Safe()||transfer!=null)return;
        var dlg=new Microsoft.Win32.OpenFolderDialog{Title="Choose your GGUF folder",InitialDirectory=modelFolder};
        if(dlg.ShowDialog(this)==true){worker.Send(new{op="folder",path=dlg.FolderName});ClosePanel();}
    }
    async Task FetchModel(CancellationToken token){
        string folder=modelFolder,final=Path.Combine(folder,FileName),part=final+".aperture.part";
        if(File.Exists(part)&&File.GetAttributes(part).HasFlag(FileAttributes.ReparsePoint))throw new IOException("Choose a folder without linked partial downloads.");
        if(File.Exists(final))throw new IOException("This file already exists. Open the local GGUF instead.");
        using var client=new HttpClient{Timeout=TimeSpan.FromMinutes(5)};
        await using(var file=new FileStream(part,FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None,262144,true)){
            long done=file.Length;
            if(done>ExpectedSize)throw new IOException("Partial download is too large. Check your models folder.");
            if(new DriveInfo(Path.GetPathRoot(final)).AvailableFreeSpace<ExpectedSize-done)throw new IOException("Free more space in your model library to continue.");
            if(done<ExpectedSize){
                transferStatus.Text="Connecting to Hugging Face…";
                using var request=new HttpRequestMessage(HttpMethod.Get,DefaultModelUrl);
                if(done>0)request.Headers.Range=new RangeHeaderValue(done,null);
                using var response=await client.SendAsync(request,HttpCompletionOption.ResponseHeadersRead,token);
                response.EnsureSuccessStatusCode();
                if(response.StatusCode==System.Net.HttpStatusCode.PartialContent){
                    var range=response.Content.Headers.ContentRange;
                    if(range?.From!=done||range.Length!=ExpectedSize)throw new IOException("Server returned the wrong download range.");
                }else if(done>0)throw new IOException("The server did not resume. Your partial download is safe.");
                file.Position=done;
                await using var body=await response.Content.ReadAsStreamAsync(token);
                byte[] buf=new byte[524288];long next=0;
                while(true){
                    int n=await body.ReadAsync(buf,token);if(n==0)break;
                    if(done+n>ExpectedSize)throw new IOException("Unexpected file size.");
                    await file.WriteAsync(buf.AsMemory(0,n),token);done+=n;
                    if(done>=next){transferStatus.Text=$"{done/1e9:F2} of 17.63 GB   ·   {(double)done/ExpectedSize:P1}";next=done+4194304;}
                }
            }
            if(done!=ExpectedSize)throw new IOException("Interrupted. Choose download to resume.");
            transferStatus.Text="Verifying SHA-256…";file.Position=0;
            if(Convert.ToHexString(await SHA256.HashDataAsync(file,token))!=Hash)throw new IOException("Verification failed. Inspect the .aperture.part file before retrying.");
        }
        File.Move(part,final);
        if(folder==modelFolder&&!busy&&!loading)worker.Send(new{op="folder",path=folder});
    }
}
