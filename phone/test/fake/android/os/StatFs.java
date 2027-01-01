package android.os;
public class StatFs { public static long free = 50000000000L; public StatFs(String p) { } public long getAvailableBytes() { return free; } public long getTotalBytes() { return 128000000000L; } }
