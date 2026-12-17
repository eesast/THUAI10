using Avalonia.Data.Converters;
using Avalonia.Media;

namespace Thuai10.Launcher;

/// <summary>界面辅助转换器，只做显示判断与字符串整理，不涉及业务逻辑。</summary>
public static class Converters
{
    public static readonly IValueConverter HasText = new FuncValueConverter<string?, bool>(
        value => !string.IsNullOrWhiteSpace(value));

    private static readonly IBrush PrimaryBrush = new SolidColorBrush(Color.Parse("#1D1D1F"));
    private static readonly IBrush SecondaryBrush = new SolidColorBrush(Color.Parse("#6E6E73"));
    private static readonly IBrush DangerBrush = new SolidColorBrush(Color.Parse("#C4314B"));
    private static readonly IBrush SuccessBrush = new SolidColorBrush(Color.Parse("#1E7F4F"));

    /// <summary>版本号是否为已检查到的真实版本（空值与“尚未检查”都不算）。</summary>
    public static readonly IValueConverter HasRealVersion = new FuncValueConverter<string?, bool>(
        value => !string.IsNullOrWhiteSpace(value) && value != "尚未检查");

    /// <summary>文档相对路径 → 去掉 .md 的文件名。</summary>
    public static readonly IValueConverter DocumentTitle = new FuncValueConverter<string?, string>(
        value => string.IsNullOrWhiteSpace(value) ? string.Empty : Path.GetFileNameWithoutExtension(value));

    /// <summary>文档相对路径 → 所在子目录（根目录文档返回空串）。</summary>
    public static readonly IValueConverter DocumentDirectory = new FuncValueConverter<string?, string>(
        value =>
        {
            if (string.IsNullOrWhiteSpace(value)) return string.Empty;
            string? directory = Path.GetDirectoryName(value);
            return string.IsNullOrEmpty(directory) ? string.Empty : directory.Replace('\\', '/');
        });

    /// <summary>文档是否位于子目录中（决定第二行是否显示）。</summary>
    public static readonly IValueConverter HasDocumentDirectory = new FuncValueConverter<string?, bool>(
        value => !string.IsNullOrWhiteSpace(value)
                 && !string.IsNullOrEmpty(Path.GetDirectoryName(value)));

    /// <summary>下载源地址 → 主机名（含端口）；无法解析时原样返回。</summary>
    public static readonly IValueConverter CatalogHost = new FuncValueConverter<string?, string>(
        value => SplitAddress(value).Host);

    /// <summary>下载源地址 → 路径；无法解析时返回空串。</summary>
    public static readonly IValueConverter CatalogPath = new FuncValueConverter<string?, string>(
        value => SplitAddress(value).Path);

    /// <summary>下载源地址 → 是否应当显示路径行。</summary>
    public static readonly IValueConverter HasCatalogPath = new FuncValueConverter<string?, bool>(
        value =>
        {
            string path = SplitAddress(value).Path;
            return path.Length > 0 && path != "/";
        });

    /// <summary>下载源为空时用次要文字，否则用主要文字。</summary>
    public static readonly IValueConverter CatalogHostBrush = new FuncValueConverter<string?, IBrush>(
        value => string.IsNullOrWhiteSpace(value) ? SecondaryBrush : PrimaryBrush);

    /// <summary>下载源为空时按钮显示“设置”，否则显示“更改”。</summary>
    public static readonly IValueConverter CatalogActionText = new FuncValueConverter<string?, string>(
        value => string.IsNullOrWhiteSpace(value) ? "设置" : "更改");

    /// <summary>安装目录 → 用 ~ 缩写后的单行显示文本。</summary>
    public static readonly IValueConverter InstallRootDisplay = new FuncValueConverter<string?, string>(
        value =>
        {
            string path = Path.TrimEndingDirectorySeparator(value?.Trim() ?? string.Empty);
            if (path.Length == 0) return "尚未选择安装目录";

            string home = Path.TrimEndingDirectorySeparator(
                Environment.GetFolderPath(Environment.SpecialFolder.UserProfile));
            if (home.Length == 0) return path;

            StringComparison comparison = OperatingSystem.IsWindows()
                ? StringComparison.OrdinalIgnoreCase
                : StringComparison.Ordinal;

            if (path.Equals(home, comparison)) return "~";
            if (path.StartsWith(home + Path.DirectorySeparatorChar, comparison))
                return "~" + path[home.Length..];
            return path;
        });

    /// <summary>安装目录是否存在（不存在时禁用“在访达中显示”）。</summary>
    public static readonly IValueConverter DirectoryExists = new FuncValueConverter<string?, bool>(
        value => !string.IsNullOrWhiteSpace(value) && Directory.Exists(value));

    /// <summary>状态文字颜色：失败为红色，成功为绿色，其余为次要文字色。</summary>
    public static readonly IValueConverter StatusBrush = new FuncValueConverter<string?, IBrush>(
        value => IsFailure(value) ? DangerBrush : IsSuccess(value) ? SuccessBrush : SecondaryBrush);

    /// <summary>状态是否为失败（“检查失败”“下载失败”开头）。</summary>
    public static readonly IValueConverter StatusIsFailure = new FuncValueConverter<string?, bool>(
        value => IsFailure(value));

    /// <summary>状态是否为成功（“已是最新”“同步完成”等开头）。</summary>
    public static readonly IValueConverter StatusIsSuccess = new FuncValueConverter<string?, bool>(
        value => IsSuccess(value));

    private static bool IsFailure(string? value) =>
        value is not null
        && (value.StartsWith("检查失败", StringComparison.Ordinal)
            || value.StartsWith("下载失败", StringComparison.Ordinal));

    private static bool IsSuccess(string? value) =>
        value is not null
        && (value.StartsWith("已是最新", StringComparison.Ordinal)
            || value.StartsWith("同步完成", StringComparison.Ordinal)
            || value.StartsWith("下载完成", StringComparison.Ordinal));

    private static (string Host, string Path) SplitAddress(string? value)
    {
        string text = value?.Trim() ?? string.Empty;
        if (text.Length == 0) return ("尚未设置下载源", string.Empty);

        if (Uri.TryCreate(text, UriKind.Absolute, out Uri? uri) && uri.Host.Length > 0)
            return (uri.Authority, uri.AbsolutePath);

        if (Uri.TryCreate("http://" + text, UriKind.Absolute, out Uri? fallback) && fallback.Host.Length > 0)
            return (fallback.Authority, fallback.AbsolutePath);

        return (text, string.Empty);
    }
}
