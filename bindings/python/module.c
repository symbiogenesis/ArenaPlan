/* SPDX-License-Identifier: Apache-2.0 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include "arenaplan.h"

static PyObject *place(PyObject *self, PyObject *args, PyObject *kwargs) {
    static char *const names[] = {"buffers", "capacity", NULL};
    PyObject *buffers;
    long long capacity;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "OL:place", names, &buffers, &capacity))
        return NULL;
    if (capacity < 0)
        return PyErr_Format(PyExc_ValueError, "capacity must be nonnegative");

    PyObject *rows = PySequence_Tuple(buffers);
    if (!rows) return NULL;
    const Py_ssize_t n = PyTuple_GET_SIZE(rows);
    if (!n) return rows;
    const hf_word count = (hf_word)n;
    const hf_word length = hf_PlanBytes(count);
    unsigned char *frame = length ? PyMem_Malloc((size_t)length) : NULL;
    if (!frame) {
        Py_DECREF(rows);
        return PyErr_NoMemory();
    }

    PyObject *result = NULL;
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject *row = PyTuple_GET_ITEM(rows, i);
        long long size, alignment, start, end;
        if (!PyTuple_Check(row)) {
            PyErr_Format(PyExc_TypeError, "buffer %zd must be a (size, alignment, start, end) tuple", i);
            goto done;
        }
        if (!PyArg_ParseTuple(row, "LLLL:buffer", &size, &alignment, &start, &end))
            goto done;
        if (hf_SetBuffer(frame, length, count, i, size, alignment, start, end) != 1) {
            PyErr_Format(PyExc_ValueError, "invalid size, alignment or lifetime at buffer %zd", i);
            goto done;
        }
    }

    hf_word status;
    Py_BEGIN_ALLOW_THREADS
    status = hf_Plan(frame, length, count, capacity);
    Py_END_ALLOW_THREADS
    if (status < count) {
        result = Py_NewRef(Py_None);
    } else if (status > count) {
        PyErr_SetString(PyExc_RuntimeError, "HoldFast rejected the placement frame");
    } else {
        result = PyTuple_New(n);
        if (!result) goto done;
        for (Py_ssize_t i = 0; i < n; ++i) {
            PyObject *offset = PyLong_FromUnsignedLongLong(hf_GetOffset(frame, length, count, i));
            if (!offset) {
                Py_CLEAR(result);
                goto done;
            }
            PyTuple_SET_ITEM(result, i, offset);
        }
    }

done:
    PyMem_Free(frame);
    Py_DECREF(rows);
    return result;
}

static PyMethodDef methods[] = {
    {"place", (PyCFunction)(void (*)(void))place, METH_VARARGS | METH_KEYWORDS,
     "place(buffers, capacity)\n--\n\n"
     "Return offsets for (size, alignment, start, end) tuples, or None if placement fails."},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef module = {
    PyModuleDef_HEAD_INIT, "arenaplan", "HoldFast interval placement.", 0, methods
};

PyMODINIT_FUNC PyInit_arenaplan(void) {
    return PyModule_Create(&module);
}
