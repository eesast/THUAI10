using Thuai10.Launcher.Services;

namespace Thuai10.Launcher.ViewModels;

/// <summary>Converts per-file transfer reports into progress for the whole download batch.</summary>
public sealed class DownloadProgressTracker
{
    private readonly Dictionary<string, (int Index, long BytesBefore, long Size)> files = new(StringComparer.Ordinal);
    private readonly long totalBytes;

    public DownloadProgressTracker(IReadOnlyList<PackageChange> changes)
    {
        int index = 0;
        foreach (PackageChange change in changes)
        {
            if (change.IsModifiedByUser) continue;
            files.Add(change.File.Path, (index++, totalBytes, change.File.Size));
            totalBytes = checked(totalBytes + change.File.Size);
        }
    }

    public int FileCount => files.Count;

    public long TotalBytes => totalBytes;

    public (double Percent, string Summary, string File) Update(string path, long received)
    {
        (int index, long before, long size) = files[path];
        long completed = before + Math.Clamp(received, 0, size);
        double percent = totalBytes > 0
            ? 100.0 * completed / totalBytes
            : 100.0 * (index + 1) / FileCount;
        return (percent,
            $"第 {index + 1} / {FileCount} 个文件 · {FormatBytes(completed)} / {FormatBytes(totalBytes)}",
            path);
    }

    public static string FormatBytes(long bytes)
    {
        if (bytes < 1024) return $"{bytes} B";
        if (bytes < 1024 * 1024) return $"{bytes / 1024.0:0.#} KB";
        if (bytes < 1024L * 1024 * 1024) return $"{bytes / (1024.0 * 1024):0.#} MB";
        return $"{bytes / (1024.0 * 1024 * 1024):0.#} GB";
    }
}
