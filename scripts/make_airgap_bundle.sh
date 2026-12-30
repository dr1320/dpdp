#!/usr/bin/env bash
# Build one archive that installs the platform on servers with no internet access.
#
#   scripts/make_airgap_bundle.sh --version 1.4.0 --arch amd64 [--image ghcr.io/dr1320/dpdp:1.4.0]
#                                 [--os-packages DIR] [--no-images] [--out dist/]
#
# Run it on a machine with internet access and Docker. The archive holds:
#   images/        docker save of the app, PostgreSQL, nginx, PgBouncer, Prometheus, Grafana and postgres_exporter
#   deploy/        the Compose files, the Helm chart (with dashboards and alert rules) and the Ansible playbooks
#   collections/   the Ansible collections the playbooks use, as galaxy tarballs
#   packages/      OS packages you supply with --os-packages (Docker and PostgreSQL .deb or .rpm files),
#                  laid out as packages/debian/ and packages/redhat/
#   install.sh     loads the images and runs the playbook against an inventory
#   SHA256SUMS     checksums of every file; verify with: sha256sum -c SHA256SUMS
set -euo pipefail

version="" arch="amd64" image="" os_packages="" out="dist" with_images=1
while [ $# -gt 0 ]; do
  case "$1" in
    --version) version="$2"; shift 2 ;;
    --arch) arch="$2"; shift 2 ;;
    --image) image="$2"; shift 2 ;;
    --os-packages) os_packages="$2"; shift 2 ;;
    --out) out="$2"; shift 2 ;;
    --no-images) with_images=0; shift ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done
[ -n "$version" ] || { echo "--version is required" >&2; exit 2; }
image="${image:-ghcr.io/dr1320/dpdp:$version}"
root="$(cd "$(dirname "$0")/.." && pwd)"
name="dpdp-airgap-$version-linux-$arch"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
dst="$work/$name"
mkdir -p "$dst/images" "$dst/collections" "$dst/packages/debian" "$dst/packages/redhat" "$out"

# Third-party images: keep these tags in step with deploy/compose/docker-compose.prod.yml
images=("$image" postgres:16 nginx:1.27-alpine edoburu/pgbouncer:v1.23.1-p2 prom/prometheus:v3.1.0
        grafana/grafana-oss:11.4.0 prometheuscommunity/postgres-exporter:v0.16.0)

if [ "$with_images" = 1 ]; then
  for img in "${images[@]}"; do
    file="$(echo "$img" | tr '/:' '__').tar"
    echo "fetching $img ($arch)"
    # skopeo copies exactly one architecture from the registry, which docker pull --platform cannot always do
    # for images that carry SBOM and provenance attestations. Images only on this machine go through docker save.
    if command -v skopeo >/dev/null && skopeo inspect --override-os linux --override-arch "$arch" "docker://$img" >/dev/null 2>&1; then
      skopeo copy -q --override-os linux --override-arch "$arch" "docker://$img" "docker-archive:$work/$file:$img"
      gzip -6 -c "$work/$file" > "$dst/images/$file.gz" && rm -f "$work/$file"
    else
      if ! docker pull --quiet --platform "linux/$arch" "$img" >/dev/null; then
        docker image inspect "$img" >/dev/null 2>&1 || { echo "cannot fetch $img" >&2; exit 1; }
        echo "  using the local copy of $img (check that it was built for $arch)"
      fi
      docker save "$img" | gzip -6 > "$dst/images/$file.gz"
    fi
  done
fi

echo "copying deployment files"
mkdir -p "$dst/deploy"
cp -r "$root/deploy/compose" "$root/deploy/helm" "$root/deploy/ansible" "$dst/deploy/"
cp "$root/LICENSE" "$root/THIRD-PARTY-NOTICES.md" "$dst/"
rm -rf "$dst/deploy/ansible/collections" "$dst/deploy/compose/.env" "$dst/deploy/compose/tls"

echo "downloading Ansible collections"
fetched=0
for attempt in 1 2 3; do
  if ansible-galaxy collection download -r "$root/deploy/ansible/requirements.yml" -p "$dst/collections" >/dev/null; then
    fetched=1; break
  fi
  echo "Ansible Galaxy failed (attempt $attempt), retrying" >&2; sleep $((attempt * ${GALAXY_RETRY_SECONDS:-20}))
done
if [ "$fetched" = 0 ]; then
  # Galaxy is down: take the same collections from the "ansible" package on PyPI, which ships them, and put them
  # straight into deploy/ansible/collections, where ansible.cfg looks.
  echo "Galaxy unreachable; using the collections bundled in the ansible package from PyPI" >&2
  rm -rf "$dst/collections"/* "$work/venv"
  python3 -m venv "$work/venv" && "$work/venv/bin/pip" install -q ansible
  src="$("$work/venv/bin/python" -c 'import ansible_collections; print(list(ansible_collections.__path__)[0])')"
  for c in $(sed -n 's/^ *- { *name: *\([a-z_]*\)\.\([a-z_]*\),.*/\1\/\2/p' "$root/deploy/ansible/requirements.yml"); do
    mkdir -p "$dst/deploy/ansible/collections/ansible_collections/${c%/*}"
    cp -r "$src/$c" "$dst/deploy/ansible/collections/ansible_collections/$c"
  done
  rm -rf "$work/venv"
fi

if [ -n "$os_packages" ]; then
  echo "adding OS packages from $os_packages"
  cp -r "$os_packages"/. "$dst/packages/"
fi

cat > "$dst/install.sh" <<'INSTALL'
#!/usr/bin/env bash
# Offline install. Run on the Ansible control machine inside the air-gapped network.
#   ./install.sh inventories/prod/hosts.yml        (paths are relative to deploy/ansible)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
inv="${1:?give the inventory, e.g. inventories/prod/hosts.yml}"
( cd "$here" && sha256sum --quiet -c SHA256SUMS )
if compgen -G "$here/collections/*.tar.gz" >/dev/null; then
  ansible-galaxy collection install --offline -p "$here/deploy/ansible/collections" "$here"/collections/*.tar.gz
fi
cd "$here/deploy/ansible"
ansible-playbook -i "$inv" site.yml --ask-vault-pass \
  -e dpdp_airgap=true -e dpdp_airgap_bundle_dir=/opt/dpdp-bundle -e "dpdp_airgap_source=$here" \
  -e "dpdp_image=$(cat "$here/IMAGE")" "${@:2}"
INSTALL
chmod +x "$dst/install.sh"
echo "$image" > "$dst/IMAGE"
echo "$version" > "$dst/VERSION"
( cd "$dst" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
tar -C "$work" -czf "$out/$name.tar.gz" "$name"
( cd "$out" && sha256sum "$name.tar.gz" > "$name.tar.gz.sha256" )
echo "wrote $out/$name.tar.gz"
