package devon.mq;

import java.util.Objects;
import java.util.regex.Pattern;

/**
 * Validation for participant names.
 *
 * <p>A name is used as an AMQP routing key, as part of a queue name, and as the
 * {@code reply_to} address. Keeping it to a conservative character set avoids
 * surprises with queue names, routing keys and shell tooling.
 */
public final class Names {

    private static final Pattern VALID = Pattern.compile("[A-Za-z0-9][A-Za-z0-9._-]{0,63}");

    private Names() {
    }

    /**
     * @return the name, unchanged
     * @throws IllegalArgumentException if the name is missing or invalid
     */
    public static String requireValid(String name) {
        Objects.requireNonNull(name, "name");
        if (!VALID.matcher(name).matches()) {
            throw new IllegalArgumentException(
                    "invalid name '" + name + "': expected 1-64 characters matching "
                            + "[A-Za-z0-9][A-Za-z0-9._-]");
        }
        if (name.startsWith("amq.")) {
            throw new IllegalArgumentException("name '" + name + "' is reserved: names must not start with 'amq.'");
        }
        return name;
    }

    public static boolean isValid(String name) {
        try {
            requireValid(name);
            return true;
        } catch (RuntimeException e) {
            return false;
        }
    }
}
