# -*- coding: utf-8 -*-
"""Acero sin montaje"""
__title__ = "Acero\nsin montaje"
__author__ = "Osvaldo"

import csv, codecs
from collections import defaultdict
from System.Collections.Generic import List
from pyrevit import revit, DB, forms, script

doc = revit.doc
out = script.get_output()
INVALIDO = DB.ElementId.InvalidElementId

CATEGORIAS = [
    DB.BuiltInCategory.OST_StructuralFraming,
    DB.BuiltInCategory.OST_StructuralColumns,
    DB.BuiltInCategory.OST_StructConnections,
    DB.BuiltInCategory.OST_StructConnectionPlates,
    DB.BuiltInCategory.OST_StructConnectionBolts,
    DB.BuiltInCategory.OST_StructConnectionAnchors,
    DB.BuiltInCategory.OST_StructConnectionWelds,
    DB.BuiltInCategory.OST_StructConnectionShearStuds,
    DB.BuiltInCategory.OST_GenericModel,
    DB.BuiltInCategory.OST_Rebar,
    DB.BuiltInCategory.OST_FabricReinforcement,
    DB.BuiltInCategory.OST_AreaRein,
    DB.BuiltInCategory.OST_PathRein,
    DB.BuiltInCategory.OST_Coupler,
]

CAT_SIEMPRE_ACERO = set(int(c) for c in [
    DB.BuiltInCategory.OST_Rebar,
    DB.BuiltInCategory.OST_FabricReinforcement,
    DB.BuiltInCategory.OST_AreaRein,
    DB.BuiltInCategory.OST_PathRein,
    DB.BuiltInCategory.OST_Coupler,
])

PALABRAS_ACERO = ["acero", "steel", "a36", "a572", "a992", "a500"]
TOLERANCIA_CM = 2.0


def eid_int(eid):
    return eid.Value if hasattr(eid, "Value") else eid.IntegerValue


def en_montaje(el):
    return el is not None and el.AssemblyInstanceId != INVALIDO


def es_acero(el):
    if el.Category and eid_int(el.Category.Id) in CAT_SIEMPRE_ACERO:
        return True
    try:
        if el.StructuralMaterialType == DB.Structure.StructuralMaterialType.Steel:
            return True
    except Exception:
        pass
    if isinstance(el, DB.Structure.StructuralConnectionHandler):
        return True
    cat = el.Category
    if cat and cat.Name and "onex" in cat.Name.lower():
        return True
    try:
        for mid in el.GetMaterialIds(False):
            m = doc.GetElement(mid)
            if m and any(p in m.Name.lower() for p in PALABRAS_ACERO):
                return True
    except Exception:
        pass
    for src in (el, doc.GetElement(el.GetTypeId())):
        if src is None:
            continue
        p = src.get_Parameter(DB.BuiltInParameter.STRUCTURAL_MATERIAL_PARAM)
        if p and p.AsElementId() != INVALIDO:
            m = doc.GetElement(p.AsElementId())
            if m and any(k in m.Name.lower() for k in PALABRAS_ACERO):
                return True
    return False


def padre_en_montaje(el):
    sup = getattr(el, "SuperComponent", None)
    while sup is not None:
        if en_montaje(sup):
            return True
        sup = getattr(sup, "SuperComponent", None)
    return False


def esta_en_rojo(vista, eid):
    try:
        ogs = vista.GetElementOverrides(eid)
        c = ogs.ProjectionLineColor
        return c.IsValid and c.Red == 255 and c.Green == 0 and c.Blue == 0
    except Exception:
        return False


mapa_conexiones = defaultdict(list)
for h in DB.FilteredElementCollector(doc).OfClass(DB.Structure.StructuralConnectionHandler):
    try:
        for cid in h.GetConnectedElementIds():
            mapa_conexiones[eid_int(cid)].append(h)
    except Exception:
        pass


def candidatos_anfitrion(el):
    cands = []
    if hasattr(el, "GetHostId"):
        try:
            hid = el.GetHostId()
            if hid != INVALIDO:
                cands.append((doc.GetElement(hid), u"Anfitrion del armado"))
        except Exception:
            pass
    host = getattr(el, "Host", None)
    if host is not None:
        cands.append((host, u"Anfitrion"))
    sup = getattr(el, "SuperComponent", None)
    if sup is not None:
        cands.append((sup, u"Familia padre"))
    if isinstance(el, DB.Structure.StructuralConnectionHandler):
        for cid in el.GetConnectedElementIds():
            cands.append((doc.GetElement(cid), u"Elemento conectado"))
    bb = el.get_BoundingBox(None)
    if bb is not None:
        tol = TOLERANCIA_CM / 30.48
        off = DB.XYZ(tol, tol, tol)
        outline = DB.Outline(bb.Min - off, bb.Max + off)
        cats_vecinos = CATEGORIAS + [
            DB.BuiltInCategory.OST_Floors,
            DB.BuiltInCategory.OST_Walls,
            DB.BuiltInCategory.OST_StructuralFoundation
        ]
        vecinos = (DB.FilteredElementCollector(doc)
                   .WherePasses(DB.ElementMulticategoryFilter(List[DB.BuiltInCategory](cats_vecinos)))
                   .WhereElementIsNotElementType()
                   .WherePasses(DB.BoundingBoxIntersectsFilter(outline))
                   .Excluding(List[DB.ElementId]([el.Id])))
        for v in vecinos:
            if en_montaje(v):
                cands.append((v, u"Contacto"))
    return cands


def montaje_sugerido(el):
    encontrados = []
    for c, metodo in candidatos_anfitrion(el):
        if c is None:
            continue
        if en_montaje(c):
            encontrados.append((doc.GetElement(c.AssemblyInstanceId), c, metodo))
        elif padre_en_montaje(c):
            sup = c.SuperComponent
            while sup is not None and not en_montaje(sup):
                sup = sup.SuperComponent
            encontrados.append((doc.GetElement(sup.AssemblyInstanceId), c, metodo))
    if not encontrados:
        host = next((c for c, _ in candidatos_anfitrion(el) if c is not None), None)
        return None, host, u"Anfitrion sin montaje" if host else u"Sin anfitrion", []
    principal = encontrados[0]
    otros = sorted(set(a.Name for a, _, _ in encontrados if a.Id != principal[0].Id))
    return principal[0], principal[1], principal[2], otros


def nivel(el):
    for bip in (DB.BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM,
                DB.BuiltInParameter.FAMILY_BASE_LEVEL_PARAM,
                DB.BuiltInParameter.SCHEDULE_LEVEL_PARAM):
        p = el.get_Parameter(bip)
        if p and p.AsElementId() != INVALIDO:
            return doc.GetElement(p.AsElementId()).Name
    if el.LevelId != INVALIDO:
        return doc.GetElement(el.LevelId).Name
    return "-"


def valor(el, bip):
    p = el.get_Parameter(bip)
    return p.AsValueString() if p and p.HasValue else ""


def etiqueta(d):
    nom_asm = d["asm"].Name if d["asm"] else u"(sin sugerencia)"
    return u"{} | {} | {} -> {}".format(eid_int(d["el"].Id), d["cat"], d["tipo"], nom_asm)


def aislar(lista_datos):
    ids = set()
    for d in lista_datos:
        ids.add(d["el"].Id)
        if d["asm"]:
            ids.update(d["asm"].GetMemberIds())
        elif d["host"]:
            ids.add(d["host"].Id)
    vista = doc.ActiveView
    with revit.Transaction(u"Aislar acero sin montaje"):
        vista.IsolateElementsTemporary(List[DB.ElementId](list(ids)))
        ogs = DB.OverrideGraphicSettings()
        rojo = DB.Color(255, 0, 0)
        ogs.SetProjectionLineColor(rojo)
        ogs.SetCutLineColor(rojo)
        patron = next((p for p in DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement)
                       if p.GetFillPattern().IsSolidFill), None)
        if patron:
            ogs.SetSurfaceForegroundPatternId(patron.Id)
            ogs.SetSurfaceForegroundPatternColor(rojo)
        for d in lista_datos:
            vista.SetElementOverrides(d["el"].Id, ogs)
    revit.get_selection().set_to([d["el"].Id for d in lista_datos])
    try:
        revit.uidoc.ShowElements(List[DB.ElementId]([d["el"].Id for d in lista_datos]))
    except Exception:
        pass


# ---------- Recoleccion ----------
solo_vista = __shiftclick__  # noqa
filtro = DB.ElementMulticategoryFilter(List[DB.BuiltInCategory](CATEGORIAS))
col = (DB.FilteredElementCollector(doc, doc.ActiveView.Id) if solo_vista else DB.FilteredElementCollector(doc))
elementos = list(col.WherePasses(filtro).WhereElementIsNotElementType().ToElements())
handlers = list(DB.FilteredElementCollector(doc).OfClass(DB.Structure.StructuralConnectionHandler))
ids_vistos = set(eid_int(e.Id) for e in elementos)
elementos += [h for h in handlers if eid_int(h.Id) not in ids_vistos and not solo_vista]

total_acero, sueltos, limpiar_ids = 0, [], []
vista_activa = doc.ActiveView

for el in elementos:
    if not es_acero(el):
        continue
    total_acero += 1
    if not en_montaje(el) and not padre_en_montaje(el):
        sueltos.append(el)
    elif esta_en_rojo(vista_activa, el.Id):
        limpiar_ids.append(el.Id)

if limpiar_ids:
    ogs_reset = DB.OverrideGraphicSettings()
    with revit.Transaction(u"Limpiar resaltado rojo"):
        for eid in limpiar_ids:
            vista_activa.SetElementOverrides(eid, ogs_reset)
        if not sueltos:
            try:
                vista_activa.DisableTemporaryViewMode(DB.TemporaryViewMode.TemporaryHideIsolate)
            except Exception:
                pass

if not sueltos:
    forms.alert(u"Todos los {} elementos de acero pertenecen a un montaje.".format(total_acero))
else:
    datos = []
    with forms.ProgressBar(title=u"Buscando montaje sugerido... ({value}/{max_value})") as pb:
        for i, el in enumerate(sueltos):
            asm, host, metodo, otros = montaje_sugerido(el)
            datos.append({
                "el": el, "asm": asm, "host": host, "metodo": metodo, "otros": otros,
                "cat": el.Category.Name if el.Category else "-",
                "fam": valor(el, DB.BuiltInParameter.ELEM_FAMILY_PARAM),
                "tipo": el.Name, "nivel": nivel(el),
            })
            pb.update_progress(i + 1, len(sueltos))

    con_sugerencia = [d for d in datos if d["asm"] is not None]

    out.print_md(u"# Acero sin montaje")
    alcance = u"vista activa" if solo_vista else u"todo el modelo"
    porc = 100.0 * len(sueltos) / total_acero
    resumen = u"**{}** de **{}** elementos sueltos ({:.1f}%) - {} | **{}** con sugerencia".format(
        len(sueltos), total_acero, porc, alcance, len(con_sugerencia))
    out.print_md(resumen)

    out.print_md(u"## Detalle")
    filas_tabla = []
    for d in sorted(datos, key=lambda x: (x["asm"] is None, x["nivel"], x["cat"])):
        filas_tabla.append([
            out.linkify(d["el"].Id),
            d["cat"], d["tipo"], d["nivel"],
            out.linkify(d["host"].Id) if d["host"] else "-",
            d["metodo"],
            d["asm"].Name if d["asm"] else u"**-- revisar --**",
            u", ".join(d["otros"]) if d["otros"] else "",
        ])
    columnas_tabla = [u"Id", u"Categoria", u"Tipo", u"Nivel", u"Anfitrion", u"Metodo", u"Montaje sugerido", u"Otros posibles"]
    out.print_table(filas_tabla, columns=columnas_tabla)
    out.print_md(u"*Nota: Metodo Contacto = sugerencia por cercania geometrica, verificar visualmente.*")

    while True:
        opciones_menu = [
            u"Aislar un elemento y su montaje sugerido",
            u"Aislar todos los sueltos",
            u"Agregar a montaje sugerido",
            u"Quitar resaltado rojo",
            u"Exportar CSV",
            u"Salir"
        ]
        msg_menu = u"{} elementos sueltos. Que deseas hacer?".format(len(datos))
        accion = forms.CommandSwitchWindow.show(opciones_menu, message=msg_menu)

        if accion in (None, u"Salir"):
            break

        elif accion == u"Aislar un elemento y su montaje sugerido":
            opciones = {etiqueta(d): d for d in datos}
            elegido = forms.SelectFromList.show(sorted(opciones.keys()), title=u"Elige el elemento a revisar", button_name=u"Aislar")
            if elegido:
                aislar([opciones[elegido]])
                break

        elif accion == u"Aislar todos los sueltos":
            aislar(datos)
            break

        elif accion == u"Agregar a montaje sugerido":
            opciones = {etiqueta(d): d for d in con_sugerencia}
            if not opciones:
                forms.alert(u"Ningun elemento tiene montaje sugerido.")
                continue
            elegidos = forms.SelectFromList.show(sorted(opciones.keys()), multiselect=True, title=u"Elige que piezas agregar", button_name=u"Agregar")
            if not elegidos:
                continue
            confirmar = forms.alert(u"Se agregaran {} elementos a sus montajes sugeridos. Continuar?".format(len(elegidos)), yes=True, no=True)
            if not confirmar:
                continue
            ok, fallo = 0, []
            ogs_limpio = DB.OverrideGraphicSettings()
            with revit.Transaction(u"Agregar acero a montajes"):
                for k in elegidos:
                    d = opciones[k]
                    try:
                        d["asm"].AddMemberIds(List[DB.ElementId]([d["el"].Id]))
                        doc.ActiveView.SetElementOverrides(d["el"].Id, ogs_limpio)
                        ok += 1
                    except Exception as e:
                        fallo.append(u"{}: {}".format(eid_int(d["el"].Id), e))
                if ok == len(datos):
                    try:
                        doc.ActiveView.DisableTemporaryViewMode(DB.TemporaryViewMode.TemporaryHideIsolate)
                    except Exception:
                        pass
            msg = u"Agregados: {}".format(ok)
            if fallo:
                msg += u"\nNo se pudieron agregar:\n" + u"\n".join(fallo[:15])
            forms.alert(msg)
            break

        elif accion == u"Quitar resaltado rojo":
            ogs_limpio = DB.OverrideGraphicSettings()
            with revit.Transaction(u"Quitar resaltado"):
                for el in elementos:
                    if esta_en_rojo(doc.ActiveView, el.Id):
                        doc.ActiveView.SetElementOverrides(el.Id, ogs_limpio)
                for d in datos:
                    doc.ActiveView.SetElementOverrides(d["el"].Id, ogs_limpio)
                try:
                    doc.ActiveView.DisableTemporaryViewMode(DB.TemporaryViewMode.TemporaryHideIsolate)
                except Exception:
                    pass
            break

        elif accion == u"Exportar CSV":
            ruta = forms.save_file(file_ext="csv", default_name="Acero_sin_montaje")
            if ruta:
                with codecs.open(ruta, "w", "utf-8-sig") as f:
                    w = csv.writer(f)
                    w.writerow(["Id", "Categoria", "Familia", "Tipo", "Nivel", "Anfitrion Id", "Metodo", "Montaje sugerido", "Otros posibles"])
                    for d in datos:
                        fila = [
                            eid_int(d["el"].Id), d["cat"], d["fam"], d["tipo"], d["nivel"],
                            eid_int(d["host"].Id) if d["host"] else "",
                            d["metodo"], d["asm"].Name if d["asm"] else "",
                            "; ".join(d["otros"])
                        ]
                        w.writerow([unicode(x) for x in fila])  # noqa
                out.print_md(u"CSV guardado en: `{}`".format(ruta))
# === FIN DEL ARCHIVO ===