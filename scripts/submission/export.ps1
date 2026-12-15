# Export frozen manuscripts through Microsoft Word's native PDF engine.
param([Parameter(Mandatory=$true)][string]$Folder,[string]$Only = "")
$ErrorActionPreference="Stop"
$w=New-Object -ComObject Word.Application
$w.Visible=$false
$w.DisplayAlerts=0
try {
  foreach ($item in (Get-ChildItem -LiteralPath $Folder -Filter '*.docx' -File)) {
    if($item.Name -notmatch '^(Nexent|\u73af\u8bc4\u667a\u6838)' -or ($Only -and $item.BaseName -ne $Only)){continue}
    $doc=$w.Documents.Open($item.FullName,$false,$true,$false)
    try {
      $doc.Repaginate()
      $n=$doc.ComputeStatistics(2)
      $pdf=[IO.Path]::ChangeExtension($item.FullName,"pdf")
      $doc.ExportAsFixedFormat($pdf,17,$false,0,0,1,1,0,$false,$false,1,$true,$true,$false)
      Write-Output "$($item.BaseName)   $n"
    } finally {
      $doc.Close([ref]0)
      [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($doc)
    }
  }
} finally {
  $w.Quit([ref]0)
  [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($w)
}
