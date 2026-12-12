# Build environment for the armhf packages.
#
# Debian's armhf is ARMv7, and so are the armv7l wheels on PyPI. The Raspberry
# Pi Zero W is ARMv6 and kills a process that runs either with "Illegal
# instruction" (issue #598). Raspbian is the same distribution compiled for
# ARMv6, and packages built on it run on every Pi as well as on ARMv7 boards.
#
# Needs QEMU for linux/arm. Build with:
#   docker build --platform linux/arm/v6 --build-arg CODENAME=trixie .github/raspbian
ARG CODENAME=trixie

# The unpacking half of debootstrap runs natively. It stays on bookworm: the
# archive key dates from 2012, and newer releases verify signatures with sqv,
# which rejects the SHA-1 self-signature on it.
FROM --platform=$BUILDPLATFORM debian:bookworm-slim AS bootstrap
ARG CODENAME
RUN apt-get update \
  && apt-get install -y --no-install-recommends \
    ca-certificates curl debootstrap gnupg
RUN curl -fsSL https://archive.raspbian.org/raspbian.public.key \
    | gpg --dearmor > /raspbian.gpg \
  && gpg --show-keys --with-colons /raspbian.gpg \
    | grep -q '^fpr:.*:A0DA38D0D76E8B5D638872819165938D90FDDD2E:'
RUN debootstrap --foreign --arch=armhf --variant=minbase \
    --keyring=/raspbian.gpg \
    "$CODENAME" /rootfs http://archive.raspbian.org/raspbian

FROM scratch
COPY --from=bootstrap /rootfs /
# Emulate the CPU of the Pi Zero W. Anything that isn't ARMv6 crashes here
# rather than on someone's printer, and pip sees an armv6l machine, so it
# can't pick the ARMv7 wheels.
ENV QEMU_CPU=arm1176
# Prebuilt ARMv6 wheels, the same index Raspberry Pi OS uses. Whatever it
# doesn't have is compiled from source.
ENV PIP_EXTRA_INDEX_URL=https://www.piwheels.org/simple
ENV DEBIAN_FRONTEND=noninteractive
RUN /debootstrap/debootstrap --second-stage
RUN apt-get update \
  && apt-get install -y --no-install-recommends \
    binutils build-essential debhelper dh-virtualenv dpkg-dev libffi-dev \
    libssl-dev libxml2-dev libxslt-dev pkg-config python3 python3-dev \
    python3-pip python3-venv python3-virtualenv zlib1g-dev
