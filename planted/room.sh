# Root builds a room for one test. planted.py starts this text: sh -ec TEXT room PYTHON COPY FOLDER WORDS...
# unshare has already given it its own processes, network, IPC and mounts, so nothing of this can be seen from outside.
"$1" -ISc 'import fcntl, socket; fcntl.ioctl(socket.socket(), 0x8914, b"lo".ljust(16, b"\0") + b"\1\0")' # the loopback goes up
mount -t tmpfs tmpfs /dev/shm # named shared memory lies there
mount -t tmpfs tmpfs /mnt
cp -a "$2" /mnt/copy
mount --move /mnt /tmp
mount -t tmpfs tmpfs /run # over the sockets of this machine, like the ones of docker and systemd
mount -o remount,bind,ro / # otherwise two tests could still meet in another folder, and a mistake of root could do harm there
cd "/tmp/copy/$3"
shift 3
"$@"
exit # so sh stays here as the first process, and that one has to look after the children that the others leave
