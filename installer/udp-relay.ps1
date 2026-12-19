<#
Relays WSJT-X UDP datagrams without decoding or altering them.

Default topology:
  WSJT-X -> 127.0.0.1:2238 (this listener)
  relay  -> 127.0.0.1:2237 (Log4OM)
  relay  -> 127.0.0.1:2239 (optional observer)

Stop with Ctrl+C when running in a console.
#>
param(
    [int] $ListenPort = 2238,
    [int[]] $DestinationPorts = @(2237, 2239)
)

$listener = [System.Net.Sockets.UdpClient]::new($ListenPort)
$sender = [System.Net.Sockets.UdpClient]::new()
$destination = [System.Net.IPAddress]::Loopback

Write-Host "WSJT-X UDP fan-out listening on 127.0.0.1:$ListenPort"
Write-Host "Forwarding to: $($DestinationPorts -join ', ')"

try {
    while ($true) {
        $source = [System.Net.IPEndPoint]::new([System.Net.IPAddress]::Any, 0)
        $packet = $listener.Receive([ref] $source)
        foreach ($port in $DestinationPorts) {
            [void] $sender.Send($packet, $packet.Length, $destination, $port)
        }
    }
}
finally {
    $sender.Dispose()
    $listener.Dispose()
}
