package android.content;
import java.io.File;
public class Context { public static final String STORAGE_SERVICE = "storage"; public File getFilesDir() { return null; } public File getCacheDir() { return null; } public File[] getExternalFilesDirs(String s) { return new File[0]; } public Object getSystemService(String s) { return null; } public int checkSelfPermission(String s) { return 0; } public String getPackageName() { return "test"; } }
