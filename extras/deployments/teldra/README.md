# Teldra on Homedroid

[Teldra](https://github.com/brunoricardobento/Teldra) (MIT) is a web panel for Telegram channels and Google
Drive. This folder holds only the start script; the code comes unchanged from upstream.

## Package

```sh
git clone -c core.autocrlf=false --depth 1 --branch v3.15.0 https://github.com/brunoricardobento/Teldra.git
mkdir -p pkg/scripts
cp -r Teldra/LICENSE Teldra/01_Atual/{server.js,src,package.json,package-lock.json} homedroid-start.sh pkg/
cp -r Teldra/01_Atual/scripts/tipos-google pkg/scripts/
printf 'ignore-scripts=true\nfund=false\naudit=false\n' > pkg/.npmrc
tar czf homedroid-teldra.tar.gz -C pkg .
```

In Homedroid: Deployments → New deployment → Upload an archive, port `8388`, start command
`sh homedroid-start.sh`. Homedroid runs `npm ci` itself (about 1 minute on an RK3328).

## Use

The first start prints the access link once in the deployment log; bookmark it. The token is kept in
`/etc/teldra/token`, so the link survives restarts. Anyone with the link and network access gets in: keep it
private. Homedroid's own Open button has no token and shows 401. Data lives in `/var/lib/teldra`.

## Limits

- Listens on `127.0.0.1` only: Tailscale reaches it, the Wi-Fi LAN does not.
- No drive mount (`--sem-montar`): Android keeps `/dev/fuse` for root.
- Casting to a TV can buffer up to 6 GB on disk and opens port 8390 on all interfaces.
- `xlsx` 0.18.5 has two high-severity advisories (GHSA-4r6h-8v6p-xvw6, GHSA-5pgg-2g8v-p4x9): do not open
  untrusted Excel files in its editor. The `telegram` npm package it uses is archived.
- Tested: start, token, restart, on/off switch. Not tested: sign-in, uploads and downloads, Google Drive.

`../service-power` has the matching Home Assistant switch.
