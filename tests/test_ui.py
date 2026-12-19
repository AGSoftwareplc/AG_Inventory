import ui


def test_button_icons_and_neutral_class():
    html = ('<button>Save</button><a class="btn light" href="/">Back to products</a>'
            '<button class="x">×</button><button>+ Add line</button><button class="pin">Save</button>'
            '<script>var s = "<button>Save</button>";</script>')
    out = ui.decorate(html)
    assert '<button><span class="bi" aria-hidden="true">✓</span> Save</button>' in out
    assert 'class="btn light neutral"' in out and '←</span> Back to products' in out
    assert '<button class="x">×</button>' in out and '<button>+ Add line</button>' in out
    assert '<button class="pin">Save</button>' in out
    assert 'var s = "<button>Save</button>"' in out  # scripts are left alone


def test_icons_survive_translation(client=None):
    import i18n
    out = i18n.page(ui.decorate('<main><button>Save</button></main>'), 'am')
    assert '✓</span>' in out
