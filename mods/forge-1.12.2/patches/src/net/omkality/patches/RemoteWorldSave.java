package net.omkality.patches;

import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.event.CommandEvent;
import net.minecraftforge.fml.common.eventhandler.EventPriority;
import net.minecraftforge.fml.common.eventhandler.SubscribeEvent;
import org.apache.logging.log4j.Logger;

/** Keep the Forge 1.12 RCON worker out of the world's save and chunk iteration. */
public final class RemoteWorldSave {
    private final Logger log;
    private final Method sender, command, parameters, name, execute, serverOf;
    private final Method onMain, schedule, send, response;
    private final Constructor<?> console, text;

    /** Bind all native operations before accepting any remote saves. */
    public static void install(Logger logger) {
        try {
            MinecraftForge.EVENT_BUS.register(new RemoteWorldSave(logger));
        } catch (ReflectiveOperationException error) {
            throw new IllegalStateException("Cannot bind DJ2 server-thread saves", error);
        }
    }

    private RemoteWorldSave(Logger logger) throws ReflectiveOperationException {
        log = logger;
        Class<?> server = Class.forName("net.minecraft.server.MinecraftServer");
        Class<?> actor = Class.forName("net.minecraft.command.ICommandSender");
        Class<?> action = Class.forName("net.minecraft.command.ICommand");
        Class<?> source = Class.forName("net.minecraft.network.rcon.RConConsoleSource");
        sender = CommandEvent.class.getMethod("getSender");
        command = CommandEvent.class.getMethod("getCommand");
        parameters = CommandEvent.class.getMethod("getParameters");
        name = action.getMethod("func_71517_b");
        execute = action.getMethod("func_184881_a", server, actor, String[].class);
        serverOf = actor.getMethod("func_184102_h");
        onMain = server.getMethod("func_152345_ab");
        schedule = server.getMethod("func_152344_a", Runnable.class);
        send = actor.getMethod("func_145747_a", Class.forName("net.minecraft.util.text.ITextComponent"));
        text = Class.forName("net.minecraft.util.text.TextComponentString").getConstructor(String.class);
        console = source.getConstructor(server);
        response = source.getMethod("func_70008_c");
    }

    private String save(Object server, Object action, String[] args) throws Exception {
        if (!Boolean.TRUE.equals(onMain.invoke(server))) {
            throw new IllegalStateException("World save outside server thread");
        }
        // Never let a late completion write to the next RCON request's output buffer.
        Object isolated = console.newInstance(server);
        execute.invoke(action, server, isolated, args);
        String reply = (String) response.invoke(isolated);
        if (args.length == 1 && reply.contains("Flushing completed") && reply.endsWith("Saved the world")) {
            log.info("DJ2 remote save completed on server thread");
            return reply + "\nOMK_DJ2_SAVE_V1 main_thread=true";
        }
        return reply;
    }

    /** Respect prior Forge cancellations and dispatch only the resolved RCON save, exactly once. */
    @SubscribeEvent(priority = EventPriority.LOWEST)
    public void intercept(CommandEvent event) throws ReflectiveOperationException {
        Object actor = sender.invoke(event);
        if (!console.getDeclaringClass().isInstance(actor)) return;
        Object action = command.invoke(event);
        if (!"save-all".equals(name.invoke(action))) return;
        event.setCanceled(true);
        String[] args = ((String[]) parameters.invoke(event)).clone();
        if (args.length != 0 && (args.length != 1 || !"flush".equals(args[0]))) {
            send.invoke(actor, text.newInstance("OMK_DJ2_SAVE_ERROR invalid_arguments"));
            return;
        }
        Object server = serverOf.invoke(actor);
        FutureTask<String> task = new FutureTask<>(() -> save(server, action, args));
        String reply;
        try {
            if (Boolean.TRUE.equals(onMain.invoke(server))) task.run();
            else schedule.invoke(server, task);
            reply = task.get(25, TimeUnit.SECONDS);
        } catch (Exception error) {
            task.cancel(false);
            if (error instanceof InterruptedException) Thread.currentThread().interrupt();
            log.warn("DJ2 remote save unconfirmed ({})", error.getClass().getSimpleName());
            reply = "OMK_DJ2_SAVE_ERROR unconfirmed";
        }
        send.invoke(actor, text.newInstance(reply));
    }
}
