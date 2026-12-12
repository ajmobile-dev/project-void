package devon.mq;

import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.CountDownLatch;

/** Command-line entry point: a runnable demo and small operational tools. */
public final class Main {

    private static final ObjectMapper JSON = new EnvelopeCodec().mapper();

    private Main() {
    }

    public static void main(String[] args) {
        if (args.length == 0) {
            usage();
            System.exit(2);
        }
        String command = args[0];
        try {
            Map<String, String> options = parseOptions(args);
            if (options.containsKey("help")) {
                usage();
                return;
            }
            switch (command) {
                case "hub" -> devon.mq.hub.HubMain.main(new String[0]);
                case "serve" -> serve(options);
                case "send" -> send(options);
                case "request" -> request(options);
                case "inbox" -> inbox(options);
                case "demo" -> demo(options);
                case "help", "--help", "-h" -> usage();
                default -> {
                    System.err.println("unknown command: " + command);
                    usage();
                    System.exit(2);
                }
            }
        } catch (BrokerException e) {
            System.err.println("error: " + describe(e));
            System.exit(1);
        } catch (IllegalArgumentException e) {
            System.err.println("usage error: " + e.getMessage());
            System.exit(2);
        } catch (Exception e) {
            System.err.println("error: " + e);
            e.printStackTrace(System.err);
            System.exit(1);
        }
    }

    private static void serve(Map<String, String> options) throws Exception {
        String name = required(options, "name");
        BrokerConfig config = config(options);
        boolean echo = options.containsKey("echo");

        try (BrokerClient client = new BrokerClient(name, config)) {
            client.onMessage(message -> {
                System.out.printf("<- %s (type=%s): %s%n",
                        message.sender(), message.type(), render(message.payload()));
                if (echo) {
                    Map<String, Object> reply = new HashMap<>();
                    reply.put("echo", message.payload());
                    reply.put("handled_by", name);
                    client.reply(message, reply);
                }
            });
            client.open();
            Runtime.getRuntime().addShutdownHook(new Thread(client::close, "mq-broker-shutdown"));
            System.out.printf("'%s' listening on %s%s. Press Ctrl-C to stop.%n",
                    name, config.queueFor(name), echo ? " (echo enabled)" : "");
            client.awaitShutdown();
        }
    }

    private static void send(Map<String, String> options) throws Exception {
        String name = required(options, "name");
        String to = required(options, "to");
        Object payload = payload(options);
        BrokerConfig config = config(options);
        BrokerClient.SendOptions sendOptions = BrokerClient.SendOptions.defaults()
                .withType(options.get("type"))
                .requireRecipient(options.containsKey("require-recipient"));

        try (BrokerClient client = new BrokerClient(name, config)) {
            client.openPublisher();
            String messageId = client.send(to, payload, sendOptions);
            System.out.printf("sent %s to %s%n", messageId, to);
        }
    }

    private static void request(Map<String, String> options) throws Exception {
        String name = required(options, "name");
        String to = required(options, "to");
        Object payload = payload(options);
        BrokerConfig config = config(options);
        Duration timeout = duration(options, "timeout", Duration.ofSeconds(5));

        try (BrokerClient client = new BrokerClient(name, config)) {
            client.open();
            Message reply = client.request(to, payload, options.get("type"), timeout);
            System.out.printf("reply from %s (type=%s, correlation_id=%s)%n",
                    reply.sender(), reply.type(), reply.correlationId());
            System.out.println(render(reply.payload()));
        }
    }

    private static void inbox(Map<String, String> options) throws Exception {
        String name = required(options, "name");
        BrokerConfig config = config(options);
        int max = intOption(options, "max", 0);

        try (BrokerClient client = new BrokerClient(name, config)) {
            CountDownLatch done = new CountDownLatch(max > 0 ? max : 1);
            client.onMessage(message -> {
                System.out.printf("<- %s (type=%s, id=%s): %s%n",
                        message.sender(), message.type(), message.id(), render(message.payload()));
                if (max > 0) {
                    done.countDown();
                }
            });

            client.open();
            if (max > 0) {
                System.out.printf("reading up to %d message(s) from %s%n", max, config.queueFor(name));
                done.await();
            } else {
                Runtime.getRuntime().addShutdownHook(new Thread(client::close, "mq-broker-shutdown"));
                System.out.printf("reading from %s. Press Ctrl-C to stop.%n", config.queueFor(name));
                client.awaitShutdown();
            }
        }
    }

    private static void demo(Map<String, String> options) throws Exception {
        BrokerConfig config = config(options);
        String run = Long.toHexString(System.nanoTime() & 0xffff_ffffL);
        String aliceName = "demo.alice." + run;
        String bobName = "demo.bob." + run;

        BrokerClient alice = new BrokerClient(aliceName, config);
        BrokerClient bob = new BrokerClient(bobName, config);
        try {
            alice.open();
            bob.open();

            alice.onMessage(message -> {
                Map<String, Object> reply = new HashMap<>();
                reply.put("echo", message.payload());
                reply.put("handled_by", aliceName);
                alice.reply(message, reply);
            });

            long started = System.nanoTime();
            Message reply = bob.request(aliceName, Map.of("hello", "world"), Duration.ofSeconds(5));
            long elapsedMs = (System.nanoTime() - started) / 1_000_000;

            System.out.printf("%s -> %s -> %s in %d ms%n", bobName, aliceName, bobName, elapsedMs);
            System.out.println("reply payload: " + render(reply.payload()));
            System.out.println("demo ok");
        } finally {
            deleteInboxQuietly(alice);
            deleteInboxQuietly(bob);
            alice.close();
            bob.close();
        }
    }

    private static BrokerConfig config(Map<String, String> options) {
        BrokerConfig config = BrokerConfig.fromEnvironment();
        if (options.containsKey("url")) {
            config = config.withUrl(options.get("url"));
        }
        if (options.containsKey("exchange")) {
            config = config.withExchange(options.get("exchange"));
        }
        if (options.containsKey("prefix")) {
            config = config.withQueuePrefix(options.get("prefix"));
        }
        return config;
    }

    private static Object payload(Map<String, String> options) throws IOException {
        if (options.containsKey("body-file")) {
            return Files.readAllBytes(Path.of(options.get("body-file")));
        }
        String body = options.get("body");
        if (body == null) {
            throw new IllegalArgumentException("missing --body or --body-file");
        }
        if (options.containsKey("json")) {
            return JSON.readValue(body, Object.class);
        }
        return body;
    }

    private static String describe(Throwable error) {
        StringBuilder message = new StringBuilder(String.valueOf(error.getMessage()));
        Throwable cause = error.getCause();
        while (cause != null) {
            message.append(" <- ").append(cause.getMessage());
            cause = cause.getCause();
        }
        return message.toString();
    }

    private static String render(Object payload) {
        if (payload == null) {
            return "null";
        }
        if (payload instanceof byte[] bytes) {
            return "<binary " + bytes.length + " bytes>";
        }
        if (payload instanceof CharSequence text) {
            return text.toString();
        }
        try {
            return JSON.writeValueAsString(payload);
        } catch (Exception e) {
            return String.valueOf(payload);
        }
    }

    private static void deleteInboxQuietly(BrokerClient client) {
        if (!client.isOpen()) {
            return;
        }
        try {
            client.deleteInbox();
        } catch (RuntimeException e) {
            System.err.println("could not delete inbox: " + e.getMessage());
        }
    }

    private static Map<String, String> parseOptions(String[] args) {
        Map<String, String> options = new LinkedHashMap<>();
        for (int i = 1; i < args.length; i++) {
            String argument = args[i];
            if (!argument.startsWith("--")) {
                throw new IllegalArgumentException("unexpected argument: " + argument);
            }
            String key = argument.substring(2);
            if (key.isEmpty()) {
                throw new IllegalArgumentException("empty option");
            }
            if (key.equals("echo") || key.equals("json")
                    || key.equals("require-recipient") || key.equals("help")) {
                options.put(key, "true");
                continue;
            }
            if (i + 1 >= args.length) {
                throw new IllegalArgumentException("missing value for --" + key);
            }
            options.put(key, args[++i]);
        }
        return options;
    }

    private static String required(Map<String, String> options, String key) {
        String value = options.get(key);
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException("missing required --" + key);
        }
        return value;
    }

    private static int intOption(Map<String, String> options, String key, int fallback) {
        String value = options.get(key);
        if (value == null) {
            return fallback;
        }
        try {
            return Integer.parseInt(value);
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException("--" + key + " must be an integer: " + value);
        }
    }

    private static Duration duration(Map<String, String> options, String key, Duration fallback) {
        String value = options.get(key);
        if (value == null) {
            return fallback;
        }
        try {
            return Duration.ofMillis((long) (Double.parseDouble(value) * 1000.0));
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException("--" + key + " must be a number of seconds: " + value);
        }
    }

    private static void usage() {
        System.out.println("""
                mq-broker - addressed point-to-point messaging over RabbitMQ

                Usage:
                  java -jar mq-broker.jar <command> [options]

                Commands:
                  hub      Run the durable conversation MCP server (see docs/mcp-hub.md).
                  serve    --name NAME [--echo]
                           Listen on NAME's inbox and print each message.
                           --echo replies to every message with its payload.
                  send     --name NAME --to NAME (--body TEXT | --body-file PATH)
                           [--json] [--type TYPE] [--require-recipient]
                           Send one message and exit. --json parses the body as JSON.
                  request  --name NAME --to NAME (--body TEXT | --body-file PATH)
                           [--json] [--type TYPE] [--timeout SECONDS]
                           Send, wait for a correlated reply, print it.
                  inbox    --name NAME [--max N]
                           Print incoming messages; --max exits after N.
                  demo     Start two in-process participants and run one request/reply.

                Common options:
                  --url URL          AMQP URL (default amqp://guest:guest@127.0.0.1:5672)
                  --exchange NAME    direct exchange (default mq.direct)
                  --prefix PREFIX    queue name prefix (default mq.inbox.)

                Environment:
                  MQ_BROKER_URL, MQ_BROKER_EXCHANGE, MQ_BROKER_QUEUE_PREFIX,
                  MQ_BROKER_PREFETCH, MQ_BROKER_MAX_MESSAGE_BYTES,
                  MQ_BROKER_CONFIRM_TIMEOUT_MS, MQ_BROKER_CONNECT_TIMEOUT_MS
                """);
    }
}
