from one_fm.grd.processa import retire_workflow


def execute():
	# No open Asset Movement on any site, so there is nothing to backfill onto the map.
	retire_workflow("Asset Movement", "Asset Movement", ["Asset Movement - Employee"])
