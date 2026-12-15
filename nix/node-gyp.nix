{
  fetchurl,
  lib,
  makeWrapper,
  runCommand,
  runtimeNode,
}:

let
  # The published CLI includes its build sources. Materialize its small,
  # locked dependency tree without executing npm or package install scripts.
  lock = lib.importJSON ./node-gyp/package-lock.json;
  packages = removeAttrs lock.packages [ "" ];
  version = (lib.importJSON ./node-gyp/package.json).dependencies.node-gyp;
  unpack = path: package:
    assert builtins.match "node_modules/[a-zA-Z0-9_-][a-zA-Z0-9._-]*" path != null;
    assert lib.hasPrefix "sha512-" package.integrity;
    assert lib.hasPrefix "https://registry.npmjs.org/" package.resolved;
    let
      archive = fetchurl {
        url = package.resolved;
        hash = package.integrity;
      };
    in
    ''
      mkdir -p "$out/lib/${path}"
      tar --no-same-owner -xzf ${archive} -C "$out/lib/${path}" --strip-components=1
    '';
in
assert packages."node_modules/node-gyp".version == version;
runCommand "node-gyp-${version}" {
  inherit version;
  pname = "node-gyp";
  nativeBuildInputs = [ makeWrapper ];
  meta = {
    description = "Node.js native addon build tool";
    homepage = "https://github.com/nodejs/node-gyp";
    license = lib.licenses.mit;
    mainProgram = "node-gyp";
  };
} ''
  ${lib.concatStringsSep "\n" (lib.mapAttrsToList unpack packages)}
  mkdir -p "$out/bin"
  makeWrapper "${runtimeNode}/bin/node" "$out/bin/node-gyp" \
    --add-flags "$out/lib/node_modules/node-gyp/bin/node-gyp.js" \
    --set npm_config_nodedir "${runtimeNode}"
  test "$("$out/bin/node-gyp" --version)" = "v${version}"
''
