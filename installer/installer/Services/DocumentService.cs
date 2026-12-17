namespace Thuai10.Launcher.Services;

public sealed class DocumentService
{
    public IReadOnlyList<string> List(string packageRoot)
    {
        string docs = Path.Combine(packageRoot, "docs");
        if (!Directory.Exists(docs))
        {
            return Array.Empty<string>();
        }

        return Directory.EnumerateFiles(docs, "*.md", SearchOption.AllDirectories)
            .Select(path => Path.GetRelativePath(docs, path))
            .OrderBy(path => path, StringComparer.OrdinalIgnoreCase)
            .ToList();
    }

    public async Task<string> ReadAsync(string packageRoot, string relative, CancellationToken token)
    {
        string docs = Path.GetFullPath(Path.Combine(packageRoot, "docs"));
        if (Directory.Exists(docs)
            && (File.GetAttributes(docs) & FileAttributes.ReparsePoint) != 0)
        {
            throw new InvalidDataException("文档目录是符号链接，拒绝读取。");
        }

        string path = Path.GetFullPath(Path.Combine(docs, relative));
        string prefix = Path.TrimEndingDirectorySeparator(docs) + Path.DirectorySeparatorChar;
        if (!path.StartsWith(prefix, OperatingSystem.IsWindows()
                ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal)
            || !path.EndsWith(".md", StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidDataException("文档路径不安全。");
        }

        string current = docs;
        foreach (string segment in relative.Replace('\\', '/').Split('/'))
        {
            if (segment.Length == 0 || segment is "." or "..")
            {
                throw new InvalidDataException("文档路径不安全。");
            }

            current = Path.Combine(current, segment);
            if ((File.Exists(current) || Directory.Exists(current))
                && (File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
            {
                throw new InvalidDataException("拒绝读取符号链接文档。");
            }
        }

        return await File.ReadAllTextAsync(path, token);
    }

    public string ResolveLink(string packageRoot, string currentDocument, string href)
    {
        if (string.IsNullOrWhiteSpace(href))
        {
            throw new InvalidDataException("文档链接为空。");
        }

        int fragment = href.IndexOf('#');
        string pathPart = fragment < 0 ? href : href[..fragment];
        if (pathPart.Contains('?') || Uri.TryCreate(pathPart, UriKind.Absolute, out _)
            || pathPart.StartsWith('/') || pathPart.StartsWith('\\'))
        {
            throw new InvalidDataException("只支持选手包内的相对文档链接。");
        }

        string decoded;
        try { decoded = Uri.UnescapeDataString(pathPart); }
        catch (UriFormatException) { throw new InvalidDataException("文档链接格式无效。"); }
        if (decoded.Contains('\\') || decoded.Contains('\0'))
        {
            throw new InvalidDataException("文档链接路径无效。");
        }

        string root = Path.GetFullPath(packageRoot);
        string source = ResolvePackageMarkdownPath(root, currentDocument);
        string target = pathPart.Length == 0 ? source : Path.GetFullPath(
            Path.Combine(Path.GetDirectoryName(source)!, decoded.Replace('/', Path.DirectorySeparatorChar)));
        string relative = Path.GetRelativePath(root, target);
        ResolvePackageMarkdownPath(root, relative);
        if (!File.Exists(target))
        {
            throw new FileNotFoundException("找不到链接指向的文档。", target);
        }
        return relative;
    }

    public Task<string> ReadPackageAsync(string packageRoot, string relative, CancellationToken token)
    {
        string path = ResolvePackageMarkdownPath(Path.GetFullPath(packageRoot), relative);
        return File.ReadAllTextAsync(path, token);
    }

    private static string ResolvePackageMarkdownPath(string root, string relative)
    {
        string path = Path.GetFullPath(Path.Combine(root, relative));
        string prefix = Path.TrimEndingDirectorySeparator(root) + Path.DirectorySeparatorChar;
        if (!path.StartsWith(prefix, OperatingSystem.IsWindows()
                ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal)
            || !path.EndsWith(".md", StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidDataException("文档路径不安全。");
        }

        string current = root;
        foreach (string segment in Path.GetRelativePath(root, path).Split(Path.DirectorySeparatorChar))
        {
            current = Path.Combine(current, segment);
            if ((File.Exists(current) || Directory.Exists(current))
                && (File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
            {
                throw new InvalidDataException("拒绝读取符号链接文档。");
            }
        }
        return path;
    }
}
