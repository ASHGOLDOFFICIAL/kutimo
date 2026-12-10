{
  description = "Kutimo development environment";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { nixpkgs, flake-utils, ... }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs {
          inherit system;
        };
      in
      {
        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            python313
            uv
            ruff
            pyright

            podman-compose
            git
            curl
            jq
            just
          ];

          env = {
            UV_PYTHON = "${pkgs.python313}/bin/python3.13";
            UV_PYTHON_DOWNLOADS = "never";
            LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [ pkgs.stdenv.cc.cc.lib ];
            PODMAN_COMPOSE_PROVIDER = "${pkgs.podman-compose}/bin/podman-compose";
          };

          shellHook = ''
            podman_socket="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/podman/podman.sock"
            if [ -z "''${DOCKER_HOST:-}" ] && [ -S "$podman_socket" ]; then
              export DOCKER_HOST="unix://$podman_socket"
              export TESTCONTAINERS_RYUK_DISABLED="''${TESTCONTAINERS_RYUK_DISABLED:-true}"
            fi
            unset podman_socket
          '';
        };
      });
}
