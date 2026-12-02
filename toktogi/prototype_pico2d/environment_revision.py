"""Select the installed A and B art revisions."""
def environment_revision(directory):
    for revision in ('leaf-r01','fungi-r01','environment-r06','environment-r05','environment-r04','environment-r03','environment-r02','environment-r01'):
        if (directory/'2D'/revision/'manifest.json').is_file():
            return revision
    return 'environment-r02'


def background_revision(asset_root):
    bundle = asset_root/'B/_production/r06/backgrounds_r06.zip'
    if not bundle.is_file():
        raise FileNotFoundError(bundle)
    return 'r06'
