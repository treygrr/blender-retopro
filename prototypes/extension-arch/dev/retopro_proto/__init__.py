from . import properties, op_remesh, ui

_modules = (properties, op_remesh, ui)


def register():
    for m in _modules:
        m.register()


def unregister():
    for m in reversed(_modules):
        m.unregister()
