# Runs D-Bus and BlueZ, and nothing else.
rm -f /run/dbus/pid /run/dbus/system_bus_socket
dbus-daemon --system --fork
# The battery plugin would hide the characteristic that has the USB-C power status.
exec /usr/libexec/bluetooth/bluetoothd --nodetach --noplugin=battery
