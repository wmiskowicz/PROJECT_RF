"""Static node tables of the GUI (no simulation code)."""

#: Signal domain of every node.
NODE_DOMAIN: dict[str, str] = {
    "rx_in": "rf", "lna_out": "rf", "dmix_out": "bb", "vga_in": "bb", "vga_out": "bb",
    "adc_in": "bb", "adc_out": "digital", "lo_rx": "rf",
    "dac_out": "bb", "umix_out": "rf", "drv_in": "rf", "pa_in": "rf", "tx_out": "rf", "lo_tx": "rf",
}
