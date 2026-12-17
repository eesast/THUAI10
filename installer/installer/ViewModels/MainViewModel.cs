using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Text.Json;
using System.Windows.Input;
using Avalonia.Threading;
using Thuai10.Launcher.Services;

namespace Thuai10.Launcher.ViewModels;

public sealed class MainViewModel : INotifyPropertyChanged, IDisposable
{
    private readonly PackageService packages = new();
    private readonly DocumentService documents = new();
    private readonly LaunchService launcher = new();
    private CancellationTokenSource? downloadCancellation;
    private PackageCheck? lastCheck;
    private bool busy;
    private string catalogAddress = string.Empty;
    private string installRoot = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "THUAI10", "package");
    private string status = "填写文件清单地址，选择安装位置，然后检查更新。";
    private string version = "尚未检查";
    private string documentText = "下载选手包后，可在这里阅读 docs 文件夹里的 Markdown 文档。";
    private string? documentAssetPath;
    private string? selectedDocument;
    private string? currentDocumentPath;
    private int documentRequestId;
    private string searchText = string.Empty;
    private string searchStatus = string.Empty;
    private string documentNavigationStatus = string.Empty;
    private double progressPercent;
    private string progressText = string.Empty;
    private string progressFile = string.Empty;
    private string stageTitle = "准备开始";
    private bool showProgress;
    private string launchLog = string.Empty;

    public event PropertyChangedEventHandler? PropertyChanged;

    public MainViewModel()
    {
        launcher.Log += message => Dispatcher.UIThread.Post(() => AppendLog(message));
        CheckCommand = new RelayCommand(async () => await CheckAsync());
        DownloadCommand = new RelayCommand(async () => await DownloadAsync());
        PauseCommand = new RelayCommand(Pause);
        RefreshDocsCommand = new RelayCommand(RefreshDocuments);
        LaunchCommand = new RelayCommand(async () => await LaunchAsync());
        StopCommand = new RelayCommand(Stop);
        LoadSettings();
        RefreshDocuments();
    }

    public string CatalogAddress
    {
        get => catalogAddress;
        set
        {
            if (catalogAddress == value) return;
            catalogAddress = value;
            lastCheck = null;
            Version = "尚未检查";
            StageTitle = "等待检查";
            Status = "下载源已更改，请重新检查更新。";
            ShowProgress = false;
            Changed();
            NotifyDownloadActions();
        }
    }

    public string InstallRoot
    {
        get => installRoot;
        set
        {
            installRoot = value;
            lastCheck = null;
            Version = "尚未检查";
            StageTitle = "等待检查";
            Status = "安装位置已更改，请重新检查更新。";
            ShowProgress = false;
            selectedDocument = null;
            currentDocumentPath = null;
            documentRequestId++;
            Changed();
            Changed(nameof(SelectedDocument));
            Changed(nameof(CurrentDocumentLabel));
            NotifyDownloadActions();
            RefreshDocuments();
        }
    }

    public string Status
    {
        get => status;
        private set { status = value; Changed(); }
    }

    public string Version
    {
        get => version;
        private set { version = value; Changed(); }
    }

    public double ProgressPercent
    {
        get => progressPercent;
        private set { progressPercent = value; Changed(); }
    }

    public string ProgressText
    {
        get => progressText;
        private set { progressText = value; Changed(); }
    }

    public string ProgressFile
    {
        get => progressFile;
        private set { progressFile = value; Changed(); }
    }

    public string StageTitle
    {
        get => stageTitle;
        private set { stageTitle = value; Changed(); }
    }

    public bool ShowProgress
    {
        get => showProgress;
        private set { showProgress = value; Changed(); }
    }

    public bool CanCheck => !busy && !string.IsNullOrWhiteSpace(CatalogAddress)
        && !string.IsNullOrWhiteSpace(InstallRoot);

    public bool CanDownload => !busy && lastCheck?.Changes.Any(change => !change.IsModifiedByUser) == true;

    public bool CanPause => busy && downloadCancellation is not null;

    public bool CanEditSettings => !busy;

    public string DownloadButtonText => busy && downloadCancellation is not null ? "正在下载"
        : busy ? "正在检查"
        : lastCheck is null ? "先检查更新"
        : CanDownload ? $"下载 {lastCheck.Changes.Count(change => !change.IsModifiedByUser)} 个文件"
        : lastCheck.Changes.Count == 0 ? "已是最新" : "无需下载";

    public string CurrentDocumentLabel => selectedDocument is null
        ? "选择文档" : Path.GetFileNameWithoutExtension(selectedDocument);

    public ObservableCollection<string> DocumentNames { get; } = new();

    public string? SelectedDocument
    {
        get => selectedDocument;
        set
        {
            selectedDocument = value;
            Changed();
            Changed(nameof(CurrentDocumentLabel));
            if (value is not null)
            {
                _ = ReadPackageDocumentAsync(Path.Combine("docs", value));
            }
        }
    }

    public string DocumentText
    {
        get => documentText;
        private set { documentText = value; Changed(); UpdateSearch(); }
    }

    public string? DocumentAssetPath
    {
        get => documentAssetPath;
        private set { documentAssetPath = value; Changed(); }
    }

    public string SearchText
    {
        get => searchText;
        set { searchText = value; Changed(); UpdateSearch(); }
    }

    public string SearchStatus
    {
        get => searchStatus;
        private set { searchStatus = value; Changed(); Changed(nameof(DocumentToolbarStatus)); }
    }

    public string DocumentToolbarStatus => string.IsNullOrEmpty(documentNavigationStatus)
        ? SearchStatus : documentNavigationStatus;

    public void SetDocumentNavigationStatus(string message)
    {
        documentNavigationStatus = message;
        Changed(nameof(DocumentToolbarStatus));
    }

    public string NavigateDocumentLink(string href)
    {
        if (currentDocumentPath is null)
        {
            throw new InvalidOperationException("请先选择一篇文档。");
        }

        string relative = documents.ResolveLink(InstallRoot.Trim(), currentDocumentPath, href);
        if (href.StartsWith('#')) return relative;
        string docsPrefix = "docs" + Path.DirectorySeparatorChar;
        if (relative.StartsWith(docsPrefix, OperatingSystem.IsWindows()
                ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal)
            && DocumentNames.Contains(relative[docsPrefix.Length..]))
        {
            SelectedDocument = relative[docsPrefix.Length..];
        }
        else
        {
            selectedDocument = null;
            Changed(nameof(SelectedDocument));
            _ = ReadPackageDocumentAsync(relative);
        }
        return relative;
    }

    public string LaunchLog
    {
        get => launchLog;
        private set { launchLog = value; Changed(); }
    }

    public ICommand CheckCommand { get; }
    public ICommand DownloadCommand { get; }
    public ICommand PauseCommand { get; }
    public ICommand RefreshDocsCommand { get; }
    public ICommand LaunchCommand { get; }
    public ICommand StopCommand { get; }

    private async Task CheckAsync()
    {
        if (busy) return;
        busy = true;
        NotifyDownloadActions();
        try
        {
            SaveSettings();
            StageTitle = "正在检查";
            Status = "正在读取云端清单并校验本地文件…";
            lastCheck = await packages.CheckAsync(CatalogAddress.Trim(), InstallRoot.Trim(), CancellationToken.None);
            Version = lastCheck.Catalog.Version;
            int protectedCount = lastCheck.Changes.Count(c => c.IsModifiedByUser);
            int downloadable = lastCheck.Changes.Count - protectedCount;
            DownloadProgressTracker tracker = new(lastCheck.Changes);
            StageTitle = downloadable > 0 ? "发现更新"
                : protectedCount > 0 ? "已保留本地修改" : "已是最新";
            ShowProgress = downloadable > 0;
            ProgressPercent = 0;
            ProgressText = downloadable > 0
                ? $"准备下载 {downloadable} 个文件 · {DownloadProgressTracker.FormatBytes(tracker.TotalBytes)}"
                : string.Empty;
            ProgressFile = string.Empty;
            Status = downloadable == 0 && protectedCount == 0
                ? "已是最新版本。"
                : $"待下载 {downloadable} 个文件；保留本地修改 {protectedCount} 个文件。";
        }
        catch (Exception error)
        {
            lastCheck = null;
            StageTitle = "检查未完成";
            ShowProgress = false;
            Status = $"检查失败：{error.Message}";
        }
        finally
        {
            busy = false;
            NotifyDownloadActions();
        }
    }

    private async Task DownloadAsync()
    {
        if (busy) return;
        if (lastCheck is null)
        {
            Status = "请先检查更新。";
            return;
        }

        busy = true;
        downloadCancellation = new CancellationTokenSource();
        NotifyDownloadActions();
        try
        {
            PackageCheck check = lastCheck;
            string targetRoot = InstallRoot.Trim();
            DownloadProgressTracker tracker = new(check.Changes);
            StageTitle = "正在同步";
            ShowProgress = true;
            Status = "正在下载…";
            IProgress<(string File, long Received, long Total)> progress =
                new Progress<(string File, long Received, long Total)>(p =>
                {
                    if (downloadCancellation is null) return;
                    (double percent, string summary, string file) = tracker.Update(p.File, p.Received);
                    ProgressPercent = percent;
                    ProgressText = summary;
                    ProgressFile = file;
                });
            await packages.InstallAsync(check, targetRoot, progress, downloadCancellation.Token);
            int protectedCount = check.Changes.Count(c => c.IsModifiedByUser);
            StageTitle = "同步完成";
            ProgressPercent = 100;
            ProgressText = $"已完成 {tracker.FileCount} 个文件 · {DownloadProgressTracker.FormatBytes(tracker.TotalBytes)}";
            ProgressFile = string.Empty;
            Status = protectedCount == 0
                ? "同步完成。"
                : $"同步完成；保留 {protectedCount} 个本地修改文件。";
            RefreshDocuments();
            lastCheck = null;
        }
        catch (OperationCanceledException)
        {
            StageTitle = "已暂停";
            Status = "已暂停；再次检查更新后可从未完成文件的断点继续。";
        }
        catch (Exception error)
        {
            StageTitle = "同步未完成";
            Status = $"下载失败：{error.Message}";
        }
        finally
        {
            downloadCancellation.Dispose();
            downloadCancellation = null;
            busy = false;
            NotifyDownloadActions();
        }
    }

    private void NotifyDownloadActions()
    {
        Changed(nameof(CanCheck));
        Changed(nameof(CanDownload));
        Changed(nameof(CanPause));
        Changed(nameof(CanEditSettings));
        Changed(nameof(DownloadButtonText));
    }

    private void Pause() => downloadCancellation?.Cancel();

    private void RefreshDocuments()
    {
        DocumentNames.Clear();
        foreach (string name in documents.List(InstallRoot.Trim()))
        {
            DocumentNames.Add(name);
        }

        if (DocumentNames.Count == 0)
        {
            SelectedDocument = null;
            currentDocumentPath = null;
            DocumentText = "当前安装目录尚无 docs/*.md 文档。";
        }
        else if (selectedDocument is null || !DocumentNames.Contains(selectedDocument))
        {
            SelectedDocument = DocumentNames[0];
        }
    }

    private async Task ReadPackageDocumentAsync(string relative)
    {
        int request = ++documentRequestId;
        try
        {
            string content = await documents.ReadPackageAsync(InstallRoot.Trim(), relative, CancellationToken.None);
            if (request == documentRequestId)
            {
                currentDocumentPath = relative;
                DocumentAssetPath = Path.GetDirectoryName(Path.GetFullPath(Path.Combine(InstallRoot.Trim(), relative)));
                DocumentText = content;
                SetDocumentNavigationStatus(string.Empty);
            }
        }
        catch (Exception error)
        {
            if (request == documentRequestId)
            {
                SetDocumentNavigationStatus($"文档读取失败：{error.Message}");
            }
        }
    }

    private void UpdateSearch()
    {
        if (string.IsNullOrWhiteSpace(SearchText))
        {
            SearchStatus = "";
            return;
        }

        int count = 0;
        int position = 0;
        while ((position = DocumentText.IndexOf(SearchText, position, StringComparison.OrdinalIgnoreCase)) >= 0)
        {
            count++;
            position += SearchText.Length;
        }

        SearchStatus = $"当前文档找到 {count} 处";
    }

    private async Task LaunchAsync()
    {
        try
        {
            AppendLog("正在检查启动配置…");
            await launcher.StartAsync(InstallRoot.Trim(), CancellationToken.None);
        }
        catch (Exception error)
        {
            AppendLog($"启动失败：{error.Message}");
        }
    }

    private void Stop() => launcher.Stop();

    private void AppendLog(string message)
    {
        LaunchLog += $"[{DateTime.Now:HH:mm:ss}] {message}{Environment.NewLine}";
        if (LaunchLog.Length > 20000) LaunchLog = LaunchLog[^15000..];
    }

    private static string SettingsPath => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "THUAI10", "launcher-settings.json");

    private void LoadSettings()
    {
        try
        {
            if (!File.Exists(SettingsPath)) return;
            LauncherSettings? settings = JsonSerializer.Deserialize<LauncherSettings>(File.ReadAllText(SettingsPath));
            if (settings is null) return;
            catalogAddress = settings.CatalogAddress ?? string.Empty;
            installRoot = settings.InstallRoot ?? installRoot;
        }
        catch (Exception) { }
    }

    private void SaveSettings()
    {
        Directory.CreateDirectory(Path.GetDirectoryName(SettingsPath)!);
        File.WriteAllText(SettingsPath, JsonSerializer.Serialize(
            new LauncherSettings { CatalogAddress = CatalogAddress, InstallRoot = InstallRoot }));
    }

    private void Changed([CallerMemberName] string? name = null)
    {
        PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(name));
    }

    public void Dispose()
    {
        downloadCancellation?.Cancel();
        launcher.Dispose();
    }

    private sealed class LauncherSettings
    {
        public string? CatalogAddress { get; set; }
        public string? InstallRoot { get; set; }
    }
}

internal sealed class RelayCommand(Action action) : ICommand
{
    public event EventHandler? CanExecuteChanged { add { } remove { } }
    public bool CanExecute(object? parameter) => true;
    public void Execute(object? parameter) => action();
}
