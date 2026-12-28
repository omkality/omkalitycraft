import java.io.*;
import java.util.*;
import java.util.zip.*;
import org.objectweb.asm.*;
import org.objectweb.asm.commons.*;

/** Local compile-only declarations, remapped with the installed Forge's SRG table.
 * No game method bodies or library resources are copied to the output mod.
 */
public final class CompileAbi extends Remapper {
    private final Map<String, String> classes = new HashMap<>();
    private final Map<String, String> fields = new HashMap<>();
    private final Map<String, String> methods = new HashMap<>();

    @Override public String map(String name) { return classes.getOrDefault(name, name); }
    @Override public String mapFieldName(String owner, String name, String desc) {
        return fields.getOrDefault(owner + "/" + name, name);
    }
    @Override public String mapMethodName(String owner, String name, String desc) {
        return methods.getOrDefault(owner + "/" + name + desc, name);
    }
    private static String last(String name) {
        return name.substring(name.lastIndexOf('/') + 1);
    }
    private void read(String path) throws IOException {
        try (BufferedReader in = new BufferedReader(new FileReader(path))) {
            for (String line; (line = in.readLine()) != null;) {
                String[] parts = line.split(" ");
                if (parts[0].equals("CL:")) classes.put(parts[1], parts[2]);
                if (parts[0].equals("FD:")) fields.put(parts[1], last(parts[2]));
                if (parts[0].equals("MD:")) methods.put(parts[1] + parts[2], last(parts[3]));
            }
        }
    }
    private void convert(ZipOutputStream out, String path) throws IOException {
        try (ZipFile jar = new ZipFile(path)) {
            Enumeration<? extends ZipEntry> files = jar.entries();
            while (files.hasMoreElements()) {
                ZipEntry file = files.nextElement();
                if (!file.getName().endsWith(".class")) continue;
                try (InputStream input = jar.getInputStream(file)) {
                    ClassReader reader = new ClassReader(input);
                    String name = map(reader.getClassName());
                    if (!name.startsWith("net/minecraft/") && !name.startsWith("net/minecraftforge/")) continue;
                    ClassWriter writer = new ClassWriter(0);
                    ClassVisitor declarations = new ClassVisitor(Opcodes.ASM5, writer) {
                        @Override public void visit(int version, int access, String id, String signature,
                                                   String parent, String[] interfaces) {
                            if (id.equals("net/minecraft/item/Item")) {
                                parent = "net/minecraftforge/registries/IForgeRegistryEntry$Impl";
                                signature = "L" + parent + "<L" + id + ";>;";
                            }
                            super.visit(version, access, id, signature, parent, interfaces);
                            // Forge adds this accessor to the dimension provider at runtime.
                            if (id.equals("net/minecraft/world/WorldProvider")) {
                                super.visitMethod(Opcodes.ACC_PUBLIC, "getDimension", "()I", null, null).visitEnd();
                            }
                        }
                    };
                    reader.accept(new ClassRemapper(declarations, this),
                        ClassReader.SKIP_CODE | ClassReader.SKIP_DEBUG | ClassReader.SKIP_FRAMES);
                    out.putNextEntry(new ZipEntry(name + ".class"));
                    out.write(writer.toByteArray());
                    out.closeEntry();
                }
            }
        }
    }
    public static void main(String[] args) throws IOException {
        CompileAbi remap = new CompileAbi();
        remap.read(args[0]);
        try (ZipOutputStream out = new ZipOutputStream(new FileOutputStream(args[1]))) {
            remap.convert(out, args[2]);
            remap.convert(out, args[3]);
        }
    }
}
