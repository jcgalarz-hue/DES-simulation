{pkgs}: {
  deps = [
    pkgs.python311Full
    pkgs.xvfb-run
    pkgs.tcl
    pkgs.tk
    pkgs.xorg.libXtst
    pkgs.xorg.libXft
    pkgs.xorg.libXrender
    pkgs.xorg.libXext
    pkgs.xorg.libxcb
    pkgs.xorg.libX11
  ];
}
