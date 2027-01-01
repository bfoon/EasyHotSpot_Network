package gm.easysolutions.pocket;
import java.io.File;
/** A stand-in for the phone, for the tests on a computer. */
final class Hub { final android.content.Context c; final java.util.HashMap<String, String> m = new java.util.HashMap<String, String>(); final File in;
    Hub(File in) { this.in = in; final File at = in; c = new android.content.Context() { @Override public File getFilesDir() { return new File(at, "own"); } @Override public File getCacheDir() { return new File(at, "cache"); } @Override public File[] getExternalFilesDirs(String s) { return new File[0]; } }; }
    String secret(String k) { return m.containsKey(k) ? m.get(k) : ""; } void secret(String k, String v) { m.put(k, v); } }
