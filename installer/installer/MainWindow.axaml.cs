using System.Diagnostics;
using System.Text;
using System.Windows.Input;
using Avalonia;
using Avalonia.Collections;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using Avalonia.Threading;
using Avalonia.VisualTree;
using ColorTextBlock.Avalonia;
using Markdown.Avalonia;
using Thuai10.Launcher.ViewModels;

namespace Thuai10.Launcher;

public partial class MainWindow : Window
{
    private readonly MainViewModel model = new();

    /// <summary>无序列表标记默认是空心圆，每次重新渲染后替换成实心圆点。</summary>
    private bool listMarkersAdjusted = true;

    /// <summary>上一次清理代码块复制按钮的时间，避免指针移动时频繁扫描视觉树。</summary>
    private DateTime lastMenuCheck = DateTime.MinValue;

    private string? pendingDocumentAnchor;

    public MainWindow()
    {
        InitializeComponent();
        // Markdown 的默认链接命令会把本地相对路径交给系统，失败时可能退出窗口。
        if (DocViewer.Engine is IMarkdownEngine2 engine)
        {
            engine.HyperlinkCommand = new DocumentLinkCommand(OpenDocumentLink);
        }
        DocViewer.PropertyChanged += (_, e) =>
        {
            if (e.Property == MarkdownScrollViewer.MarkdownProperty)
            {
                listMarkersAdjusted = false;
                Dispatcher.UIThread.Post(AdjustListMarkers, DispatcherPriority.Loaded);
                Dispatcher.UIThread.Post(HideCodeBlockMenus, DispatcherPriority.Loaded);
                Dispatcher.UIThread.Post(HideCodeBlockMenus, DispatcherPriority.Background);
                Dispatcher.UIThread.Post(() =>
                {
                    if (pendingDocumentAnchor is null) DocViewer.ScrollValue = default;
                    else ScrollToDocumentAnchor();
                }, DispatcherPriority.Background);
            }
        };
        DocViewer.AddHandler(PointerMovedEvent, OnDocPointerMoved, RoutingStrategies.Tunnel, handledEventsToo: true);
        ToolTip.SetTip(RevealButton, OperatingSystem.IsWindows()
            ? "在资源管理器中显示"
            : OperatingSystem.IsMacOS() ? "在访达中显示" : "打开文件夹");
        DataContext = model;
        SetupWindowChrome();
        AddHandler(PointerPressedEvent, OnChromePointerPressed, RoutingStrategies.Tunnel, handledEventsToo: true);
        Closed += (_, _) => model.Dispose();
        KeyDown += (_, e) =>
        {
            if (e.Key == Key.W && e.KeyModifiers.HasFlag(KeyModifiers.Meta))
            {
                e.Handled = true;
                Close();
            }
        };
    }

    /// <summary>按平台决定是否把内容延伸到标题栏，并标记样式类名。</summary>
    private void SetupWindowChrome()
    {
        if (OperatingSystem.IsMacOS())
        {
            Classes.Add("mac");
            ExtendClientAreaToDecorationsHint = true;
            ExtendClientAreaChromeHints = Avalonia.Platform.ExtendClientAreaChromeHints.PreferSystemChrome;
            ExtendClientAreaTitleBarHeightHint = 52;
        }
        else if (OperatingSystem.IsWindows())
        {
            Classes.Add("win");
            ExtendClientAreaToDecorationsHint = true;
            ExtendClientAreaChromeHints = Avalonia.Platform.ExtendClientAreaChromeHints.PreferSystemChrome;
            ExtendClientAreaTitleBarHeightHint = 52;
        }
        else
        {
            Classes.Add("linux");
            ExtendClientAreaToDecorationsHint = false;
        }

        UpdateTransparencyClass();
        PropertyChanged += (_, e) =>
        {
            if (e.Property == ActualTransparencyLevelProperty) UpdateTransparencyClass();
        };
        Opened += (_, _) => UpdateTransparencyClass();
    }

    /// <summary>系统不支持窗口透明（或 Linux）时，侧栏改用不透明底色。</summary>
    private void UpdateTransparencyClass()
    {
        // Linux 不扩展客户区，始终使用不透明侧栏；其他平台在系统不支持透明时回退。
        bool noTransparency = !OperatingSystem.IsMacOS() && !OperatingSystem.IsWindows();
        Classes.Set("opaque", noTransparency || ActualTransparencyLevel == WindowTransparencyLevel.None);
    }

    /// <summary>标题栏区域拖动窗口，双击按系统习惯缩放。</summary>
    private void OnChromePointerPressed(object? sender, PointerPressedEventArgs e)
    {
        if (!e.GetCurrentPoint(this).Properties.IsLeftButtonPressed) return;
        if (e.Source is not Visual source) return;
        if (!IsInDragRegion(source) || HasInteractiveAncestor(source)) return;

        if (e.ClickCount == 2)
        {
            WindowState = WindowState == WindowState.Maximized ? WindowState.Normal : WindowState.Maximized;
            e.Handled = true;
            return;
        }

        BeginMoveDrag(e);
    }

    private bool IsInDragRegion(Visual source)
    {
        for (Visual? visual = source; visual is not null && visual != this; visual = visual.GetVisualParent())
        {
            if (visual is Control control && control.Classes.Contains("drag")) return true;
        }

        return false;
    }

    private bool HasInteractiveAncestor(Visual source)
    {
        for (Visual? visual = source; visual is not null && visual != this; visual = visual.GetVisualParent())
        {
            if (visual is Button or TextBox or ScrollBar or ListBoxItem or TabItem or ToggleButton) return true;
        }

        return false;
    }

    private async void ChooseFolderClick(object? sender, RoutedEventArgs e)
    {
        IReadOnlyList<Avalonia.Platform.Storage.IStorageFolder> folders =
            await StorageProvider.OpenFolderPickerAsync(new()
            {
                Title = "选择选手包安装目录",
                AllowMultiple = false
            });
        if (folders.Count > 0 && folders[0].TryGetLocalPath() is string path)
        {
            model.InstallRoot = path;
        }
    }

    /// <summary>把无序列表的空心圆标记换成实心圆点；有序列表的数字保持原样。</summary>
    private void AdjustListMarkers()
    {
        if (listMarkersAdjusted) return;
        listMarkersAdjusted = true;

        foreach (CTextBlock block in DocViewer.GetVisualDescendants().OfType<CTextBlock>())
        {
            if (!block.Classes.Contains("ListMarker")) continue;
            if (block.Text is not ("○" or "◦")) continue;
            block.Content = new AvaloniaList<CInline> { new CRun { Text = "•" } };
        }
    }

    /// <summary>
    /// 代码块右上角的复制按钮由 Markdown 库在首次悬停时创建，并用本地值控制显示，
    /// 当前主题下只渲染成一个没有图标的灰块，样式选择器覆盖不了。这里在指针移动后
    /// 把这类按钮的尺寸压到 0，让它不再显示。
    /// </summary>
    private void OnDocPointerMoved(object? sender, PointerEventArgs e)
    {
        if (DateTime.UtcNow - lastMenuCheck < TimeSpan.FromMilliseconds(250)) return;
        lastMenuCheck = DateTime.UtcNow;
        Dispatcher.UIThread.Post(HideCodeBlockMenus, DispatcherPriority.Background);
    }

    private void HideCodeBlockMenus()
    {
        foreach (Button button in DocViewer.GetVisualDescendants().OfType<Button>())
        {
            if (!button.Classes.Contains("CopyButton")) continue;
            if (button.Width == 0 && button.Height == 0) continue;
            button.Width = 0;
            button.MinWidth = 0;
            button.Height = 0;
            button.MinHeight = 0;
            button.Margin = default;
            button.IsHitTestVisible = false;
        }
    }

    private void OpenDocumentLink(string href)
    {
        try
        {
            if (Uri.TryCreate(href, UriKind.Absolute, out Uri? uri))
            {
                if (uri.Scheme is not ("http" or "https"))
                {
                    throw new InvalidDataException("只允许打开 HTTP 或 HTTPS 网页链接。");
                }
                Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true });
                model.SetDocumentNavigationStatus(string.Empty);
                return;
            }

            int fragmentStart = href.IndexOf('#');
            pendingDocumentAnchor = fragmentStart < 0 ? null
                : Uri.UnescapeDataString(href[(fragmentStart + 1)..]);
            model.NavigateDocumentLink(href);
            if (href.StartsWith('#'))
            {
                Dispatcher.UIThread.Post(ScrollToDocumentAnchor, DispatcherPriority.Background);
            }
        }
        catch (Exception error)
        {
            pendingDocumentAnchor = null;
            model.SetDocumentNavigationStatus($"无法打开链接：{error.Message}");
        }
    }

    private void ScrollToDocumentAnchor()
    {
        string? anchor = pendingDocumentAnchor;
        pendingDocumentAnchor = null;
        if (string.IsNullOrWhiteSpace(anchor)) return;

        try
        {
            string key = HeadingKey(anchor);
            CTextBlock? heading = DocViewer.GetVisualDescendants().OfType<CTextBlock>()
                .FirstOrDefault(block => block.Classes.Any(name => name is
                    "Heading1" or "Heading2" or "Heading3" or "Heading4" or "Heading5" or "Heading6")
                    && HeadingKey(block.Text ?? string.Empty) == key);
            if (heading is null)
            {
                model.SetDocumentNavigationStatus($"已打开文档，但未找到段落：#{anchor}");
                return;
            }
            heading.BringIntoView();
        }
        catch (Exception error)
        {
            model.SetDocumentNavigationStatus($"段落定位失败：{error.Message}");
        }
    }

    private static string HeadingKey(string value)
    {
        StringBuilder key = new();
        foreach (char character in value.Trim().ToLowerInvariant())
        {
            if (char.IsLetterOrDigit(character) || character == '-') key.Append(character);
            else if (char.IsWhiteSpace(character)) key.Append('-');
        }
        return key.ToString();
    }

    private sealed class DocumentLinkCommand(Action<string> open) : ICommand
    {
        public event EventHandler? CanExecuteChanged { add { } remove { } }

        public bool CanExecute(object? parameter) => parameter is string;

        public void Execute(object? parameter)
        {
            if (parameter is string href) open(href);
        }
    }

    private void EditCatalogClick(object? sender, RoutedEventArgs e)
    {
        CatalogEditBox.Text = model.CatalogAddress;
        CatalogSummaryRow.IsVisible = false;
        CatalogEditRow.IsVisible = true;
        CatalogNote.IsVisible = true;
        CatalogEditBox.Focus();
        CatalogEditBox.CaretIndex = 0;
    }

    private void CancelCatalogClick(object? sender, RoutedEventArgs e) => EndCatalogEdit();

    private void CommitCatalogClick(object? sender, RoutedEventArgs e) => CommitCatalogEdit();

    private void CatalogEditKeyDown(object? sender, KeyEventArgs e)
    {
        if (e.Key is Key.Enter or Key.Return)
        {
            e.Handled = true;
            CommitCatalogEdit();
        }
        else if (e.Key == Key.Escape)
        {
            e.Handled = true;
            EndCatalogEdit();
        }
    }

    private void CommitCatalogEdit()
    {
        model.CatalogAddress = CatalogEditBox.Text?.Trim() ?? string.Empty;
        EndCatalogEdit();
    }

    private void EndCatalogEdit()
    {
        CatalogEditRow.IsVisible = false;
        CatalogSummaryRow.IsVisible = true;
        CatalogNote.IsVisible = false;
    }

    /// <summary>用系统的文件管理器打开安装目录；目录不存在时按钮已禁用。</summary>
    private void RevealInstallRootClick(object? sender, RoutedEventArgs e)
    {
        string path = model.InstallRoot.Trim();
        if (!Directory.Exists(path)) return;

        try
        {
            ProcessStartInfo start = new() { UseShellExecute = false };
            if (OperatingSystem.IsWindows())
            {
                start.FileName = "explorer";
            }
            else if (OperatingSystem.IsMacOS())
            {
                start.FileName = "open";
            }
            else
            {
                start.FileName = "xdg-open";
            }

            start.ArgumentList.Add(path);
            Process.Start(start);
        }
        catch (Exception)
        {
            // 打开文件管理器失败不影响安装器本身，忽略即可。
        }
    }
}
