set_device -name GW1NR-9C GW1NR-LV9QN88PC6/I5
add_file snn_core.v
add_file tang_top.v
add_file tang_nano_9k.cst
add_file clock.sdc
set_option -top_module tang_top
set_option -output_base_name lockbox
set_option -frequency 27
run all
